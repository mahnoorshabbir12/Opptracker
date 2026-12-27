"""Tavily search and background daily opportunity discovery runner."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import logging
import re
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Action, Opportunity, Profile, RunLog
from app.services.document_service import get_user_document_metadata
from app.services.extractor import (
    DailyBudgetExhaustedError,
    extract_opportunity_from_text,
    fetch_public_page,
    strip_html_to_main_text,
)
from app.services.pipeline import compute_learning_nudge, evaluate_opportunity
from app.services.url_guard import UnsafeURLError

logger = logging.getLogger(__name__)

MAX_SEARCHES_PER_RUN = 8
MAX_SEARCHES_PER_DAY = 16
MAX_NEW_LISTINGS_PER_RUN = 20
STALE_RUN_TIMEOUT = timedelta(minutes=30)
MANUAL_COOLDOWN = timedelta(hours=1)

# Known aggregator/blog hosts that should be deprioritized when an official or ATS link exists.
_BLOG_AGGREGATOR_HOSTS = (
    "scholarshipclaude.com",
    "scholarshipunion.com",
    "scholarshipways.com",
    "scholarshipsads.com",
    "opportunitiescorners.com",
    "opportunitydesk.org",
    "afterschoolafrica.com",
    "scholars4dev.com",
    "youthop.com",
    "brightscholarship.com",
    "scholarshippositions.com",
    "globalscholarships.com",
)

# Official program / ATS hosts that should always be preferred over blogs.
_OFFICIAL_HOST_SUFFIXES = (
    ".cern",
    "smartrecruiters.com",
    "greenhouse.io",
    "lever.co",
    "myworkdayjobs.com",
    ".edu",
    ".gov",
    ".ac.uk",
    ".ac.jp",
    ".ethz.ch",
    ".epfl.ch",
)


def url_authority_rank(url: str) -> int:
    """Lower rank = preferred source.

    0 = official institution / ATS (e.g. openlab.cern, jobs.smartrecruiters.com)
    1 = other non-blog domain (e.g. .org / company site)
    2 = known scholarship blog / aggregator
    """
    host = (urlparse(url).hostname or "").lower().strip(".")
    if not host:
        return 2
    if any(host == b or host.endswith(f".{b}") for b in _BLOG_AGGREGATOR_HOSTS):
        return 2
    if any(host == s.lstrip(".") or host.endswith(s) for s in _OFFICIAL_HOST_SUFFIXES):
        return 0
    return 1


def sort_results_preferring_official(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order search results so official/ATS URLs are processed before blog aggregators."""
    return sorted(
        results,
        key=lambda item: url_authority_rank(str(item.get("url") or "")),
    )


_TITLE_NOISE = re.compile(
    r"\b(applications?\s+open\s+for\s+(the\s+)?|how\s+to\s+apply|apply\s+now|"
    r"the|programme|program|20\d{2})\b",
    re.IGNORECASE,
)


def normalize_programme_title(title: str) -> str:
    """Normalize a listing title for cross-URL deduplication."""
    # Strip trailing site names or subtitles after |, –, —, or ": how to apply"
    cleaned = re.split(r"\s*[|–—]\s*|\s*:\s*how to apply\b", title, maxsplit=1, flags=re.IGNORECASE)[0]
    cleaned = cleaned.lower()
    cleaned = _TITLE_NOISE.sub(" ", cleaned)
    cleaned = re.sub(r"\beth\s+zurich\b", "eth", cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


_STATUS_PRIORITY = {"accepted": 4, "needs_review": 3, "new": 2, "skipped": 1, "closed": 0}


def deduplicate_opportunities(db: Session, *, user_id: str | None = None) -> int:
    """Merge duplicate programmes sharing `(normalized_title, deadline)` within one user.

    Handles both dated duplicates and `deadline=None` duplicates (e.g. two blog
    pages for the same ETH Zurich Student Summer Research Fellowship).
    Keeps the highest-authority (official/ATS) URL without losing any Action
    rows or stored `calendar_event_ids`. Returns the number of merged duplicates.
    """
    groups: dict[tuple[str, Any], list[Opportunity]] = defaultdict(list)
    opp_query = db.query(Opportunity)
    if user_id is not None:
        opp_query = opp_query.filter(Opportunity.user_id == user_id)
    for opp in opp_query.all():
        norm_title = normalize_programme_title(opp.title)
        if not norm_title:
            continue
        groups[(norm_title, opp.deadline)].append(opp)

    merged_count = 0
    for opps in groups.values():
        if len(opps) < 2:
            continue
        # Lowest url_authority_rank wins (official/ATS first); tie-break by oldest created_at
        opps_sorted = sorted(opps, key=lambda o: (url_authority_rank(o.url), o.created_at))
        winner = opps_sorted[0]
        losers = opps_sorted[1:]

        winner_actions = db.query(Action).filter(Action.opportunity_id == winner.id).all()
        primary_action = winner_actions[0] if winner_actions else None

        for loser in losers:
            # Preserve the strongest status
            if _STATUS_PRIORITY.get(loser.status, 0) > _STATUS_PRIORITY.get(winner.status, 0):
                winner.status = loser.status

            # Move or merge Action rows so calendar_event_ids are never lost
            loser_actions = db.query(Action).filter(Action.opportunity_id == loser.id).all()
            for la in loser_actions:
                if primary_action is None:
                    la.opportunity = winner
                    primary_action = la
                else:
                    # Merge unique calendar_event_ids onto the winner's action
                    seen_ids = list(primary_action.calendar_event_ids or [])
                    for eid in list(la.calendar_event_ids or []):
                        if eid not in seen_ids:
                            seen_ids.append(eid)
                    primary_action.calendar_event_ids = seen_ids
                    if la.state in {"approved", "edited"} and primary_action.state == "pending":
                        primary_action.state = la.state
                    db.delete(la)

            # Flush relationship reassignment before deleting loser so cascade="all, delete-orphan"
            # never deletes the preserved Action row.
            db.flush()
            db.delete(loser)
            merged_count += 1

    if merged_count:
        db.commit()
    return merged_count


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def mark_stale_runs_interrupted(db: Session, now: datetime | None = None) -> int:
    """Mark any unfinished run older than 30 minutes as interrupted (e.g. Render slept)."""
    ref = _as_utc(now or _utcnow())
    open_runs = db.query(RunLog).filter(RunLog.finished_at.is_(None)).all()
    marked = 0
    for run in open_runs:
        if ref - _as_utc(run.started_at) > STALE_RUN_TIMEOUT:
            run.status = "interrupted"
            run.finished_at = ref
            errors = list(run.errors or [])
            errors.append("Run marked interrupted after exceeding 30-minute timeout.")
            run.errors = errors
            marked += 1
    if marked:
        db.commit()
    return marked


def find_active_run(db: Session, now: datetime | None = None) -> RunLog | None:
    """Return an active RunLog if one started within the last 30 minutes and hasn't finished."""
    mark_stale_runs_interrupted(db, now=now)
    return (
        db.query(RunLog)
        .filter(RunLog.finished_at.is_(None))
        .order_by(RunLog.started_at.desc())
        .first()
    )


def get_daily_searches_used(
    db: Session, *, user_id: str | None = None, now: datetime | None = None
) -> int:
    """Sum Tavily searches used today: for one user when `user_id` set, else globally."""
    ref = _as_utc(now or _utcnow())
    day_start = datetime(ref.year, ref.month, ref.day, tzinfo=timezone.utc)
    query = db.query(RunLog).filter(RunLog.started_at >= day_start)
    if user_id is not None:
        query = query.filter(RunLog.user_id == user_id)
    return sum(int(r.searches_used or 0) for r in query.all())


def per_user_search_limit(db: Session, user_id: str) -> int:
    settings = get_settings()
    if user_id:
        from app.models import User

        user = db.query(User).filter(User.id == user_id).first()
        if user and user.role == "demo":
            return settings.demo_daily_search_limit
    return settings.per_user_daily_search_limit


def get_remaining_daily_searches(
    db: Session, *, user_id: str | None = None, now: datetime | None = None
) -> int:
    """Remaining searches bounded by both the user's and the global daily cap."""
    settings = get_settings()
    global_remaining = max(
        0, settings.global_daily_search_limit - get_daily_searches_used(db, now=now)
    )
    if user_id is None:
        return global_remaining
    user_remaining = max(
        0,
        per_user_search_limit(db, user_id) - get_daily_searches_used(db, user_id=user_id, now=now),
    )
    return min(global_remaining, user_remaining)


def get_manual_cooldown_seconds(
    db: Session, *, user_id: str | None = None, now: datetime | None = None
) -> int:
    """Return seconds remaining in the 1-hour cooldown for manual Search now runs."""
    ref = _as_utc(now or _utcnow())
    query = db.query(RunLog).filter(RunLog.trigger == "manual")
    if user_id is not None:
        query = query.filter(RunLog.user_id == user_id)
    last_manual = query.order_by(RunLog.started_at.desc()).first()
    if last_manual is None:
        return 0
    elapsed = ref - _as_utc(last_manual.started_at)
    remaining = (MANUAL_COOLDOWN - elapsed).total_seconds()
    return max(0, int(remaining) + (1 if remaining > int(remaining) else 0))


# Social media, video, forum, and Q&A hosts excluded from Tavily search and discovery.
EXCLUDED_SOCIAL_AND_VIDEO_HOSTS: tuple[str, ...] = (
    "youtube.com",
    "youtu.be",
    "instagram.com",
    "facebook.com",
    "fb.watch",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "reddit.com",
    "pinterest.com",
    "quora.com",
    "careervillage.org",
    "medium.com",
    "threads.net",
    "snapchat.com",
    "telegram.org",
    "t.me",
)

# URL path patterns that indicate feeds/roundups/search hubs rather than a single opportunity page.
_NON_SINGLE_PATH_RE = re.compile(
    r"(/feed/?$|/feed\.xml$|/rss/?$|/rss\.xml$|\.xml$|/tag/|/category/|/posts?/|/reel/|/watch\b|/questions?/|"
    r"/search(/|$)|/browse(/|$)|/explore(/|$)|/internships/research/[a-z-]+/?$|"
    r"/undergraduate-scholarships/?$|/graduate-scholarships/?$|/scholarships-for-[a-z0-9-]+|"
    r"/(jobs|internships|scholarships|fellowships|opportunities)/?$)",
    re.IGNORECASE,
)

_HIGH_SCHOOL_TERM_RE = re.compile(
    r"\b(high\s+school|secondary\s+school|pre[- ]?college|grades?\s+9\s*[–-]\s*12|k[- ]?12)\b",
    re.IGNORECASE,
)

_UNIVERSITY_TERM_RE = re.compile(
    r"\b(undergraduate|bachelor|b\.?\s*sc\.?|bs\b|master|m\.?\s*sc\.?|ms\b|phd|university|graduate|college\s+student)\b",
    re.IGNORECASE,
)


def is_high_school_only(title: str, eligibility: dict[str, Any] | None) -> tuple[bool, str | None]:
    """Return `(True, reason)` if eligibility text indicates a high-school-only programme."""
    elig = eligibility or {}
    degrees = [str(d).strip() for d in (elig.get("degrees") or []) if str(d).strip()]
    notes = str(elig.get("notes") or "")

    # Strongest signal: every listed degree is high-school / pre-college
    if degrees and all(_HIGH_SCHOOL_TERM_RE.search(d) for d in degrees):
        return True, f"High-school-only degrees: {degrees}"

    # Secondary signal: notes/title mention high school / grades 9-12 with no university terms
    combined_notes = f"{title} {notes}"
    if _HIGH_SCHOOL_TERM_RE.search(combined_notes) and not _UNIVERSITY_TERM_RE.search(
        f"{' '.join(degrees)} {notes}"
    ):
        return True, "High-school-only wording in eligibility/title"

    return False, None

# Title patterns that indicate roundups, trackers, lists, or generic social posts.
_ROUNDUP_TITLE_RE = re.compile(
    r"(\btop\s+\d+\b|\bbest\s+\d+\b|\b\d+\s+(fully\s+funded\s+)?(scholarships?|internships?|fellowships?|opportunities)\b|"
    r"\bthe\s+(two|three|four|five|ten)\s+most\s+powerful\b|"
    r"\bfully\s+funded\s+(scholarships?|internships?)\s+(for|in)\b|"
    r"\buniversit(?:y|ies)\s+scholarships?\s+(?:20\d{2}\s+)?for\b|"
    r"\bresearch\s+internships?\s+in\b|"
    r"\bresearch\s+programs?\s+for\s+high\s+school\b|"
    r"\bdeadlines?\s*&\s*master\s+tracker\b|\bmaster\s+tracker\b|"
    r"\blist\s+of\s+(scholarships?|internships?|fellowships?)\b|"
    r"\bis\s+calling\s+international\b|"
    r"^(youtube|instagram(\s+reel)?|facebook|tiktok|linkedin|n/a|unknown\s+opportunity|untitled)$)",
    re.IGNORECASE,
)


def is_excluded_source_url(url: str) -> bool:
    """Return True if URL belongs to a social, video, forum, or feed/roundup path."""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        return True
    if any(host == blocked or host.endswith(f".{blocked}") for blocked in EXCLUDED_SOCIAL_AND_VIDEO_HOSTS):
        return True
    if _NON_SINGLE_PATH_RE.search(parsed.path or ""):
        return True
    return False


def is_single_opportunity_listing(url: str, title: str) -> tuple[bool, str | None]:
    """Check whether `(url, title)` looks like one specific opportunity page."""
    if is_excluded_source_url(url):
        return False, "Excluded social/video/forum/feed URL"
    cleaned_title = (title or "").strip()
    if not cleaned_title:
        return False, "Empty title"
    if _ROUNDUP_TITLE_RE.search(cleaned_title):
        return False, f"Roundup/social title: {cleaned_title[:80]}"
    # Tracker repositories on GitHub are roundups, not single opportunities
    host = (urlparse(url).hostname or "").lower()
    if host == "github.com":
        return False, "GitHub tracker/repo rather than a single opportunity page"
    return True, None


def build_search_queries(profile: Profile) -> list[str]:
    """Build at most 8 focused 2027-cycle discovery queries from non-sensitive profile fields."""
    degree = profile.degree or "undergraduate computer science"
    countries = list(profile.target_countries or [])[:2]
    country_hint = f" {' '.join(countries)}" if countries else ""
    interest_hint = " ".join(list(profile.interests or [])[:2])
    skill_hint = " ".join(list(profile.skills or [])[:2])

    queries = [
        f"fully funded scholarship {degree}{country_hint} 2027 application deadline",
        f"research internship {degree} {interest_hint}{country_hint} 2027 apply",
        f"undergraduate research programme {skill_hint}{country_hint} 2027 deadline",
        f"fully funded exchange program {degree}{country_hint} 2027 applications open",
        f"summer internship {skill_hint} international students 2027 deadline",
        f"global fellowship scholarship {interest_hint} 2027 official apply",
        f"paid research fellowship {degree} 2027{country_hint} deadline",
        f"funded summer school {interest_hint} students 2027 apply",
    ]
    return [q.strip() for q in queries[:MAX_SEARCHES_PER_RUN]]


def tavily_search(query: str, max_results: int = 5) -> list[dict[str, Any]]:
    """Search the web via Tavily API, excluding video/social/forum hosts."""
    settings = get_settings()
    if not settings.tavily_api_key:
        raise RuntimeError("TAVILY_API_KEY is not configured.")
    from tavily import TavilyClient

    client = TavilyClient(api_key=settings.tavily_api_key)
    response = client.search(
        query=query,
        max_results=max_results,
        search_depth="basic",
        exclude_domains=list(EXCLUDED_SOCIAL_AND_VIDEO_HOSTS),
    )
    return list(response.get("results") or [])


def _refresh_existing_opportunities(
    db: Session,
    profile_dict: dict[str, Any],
    *,
    user_id: str,
    uploaded_docs: list[dict[str, Any]] | None = None,
) -> None:
    """Follow-up & Learning node: refresh scores, close expired items, apply feedback nudge."""
    all_opps = db.query(Opportunity).filter(Opportunity.user_id == user_id).all()
    accepted_count = sum(1 for o in all_opps if o.status == "accepted")
    skipped_count = sum(1 for o in all_opps if o.status == "skipped")
    nudge = compute_learning_nudge(accepted_count, skipped_count)

    for opp in all_opps:
        evaluated = evaluate_opportunity(
            deadline=opp.deadline,
            eligibility_rules=dict(opp.eligibility or {}),
            required_docs=list(opp.required_docs or []),
            opportunity_terms=[opp.title, opp.type],
            profile=profile_dict,
            current_status=opp.status,
            fit_nudge=nudge,
            uploaded_docs=uploaded_docs,
        )
        opp.fit = evaluated["fit"]
        opp.score = evaluated["score"]
        if evaluated["status"] == "closed" or opp.status in {"new", "needs_review"}:
            opp.status = evaluated["status"]
    db.commit()


def execute_daily_run(
    db: Session,
    run_id: str,
    *,
    user_id: str,
    search_fn=None,
    fetch_fn=None,
    extract_fn=None,
) -> RunLog:
    """Execute one user-scoped discovery run bounded by per-user/global daily limits."""
    run = db.query(RunLog).filter(RunLog.id == run_id).first()
    if run is None:
        raise ValueError(f"RunLog {run_id} not found")
    if user_id != run.user_id:
        raise ValueError("Run does not belong to this user")

    active_search = search_fn or tavily_search
    active_fetch = fetch_fn or fetch_public_page
    active_extract = extract_fn or extract_opportunity_from_text

    profile = db.query(Profile).filter(Profile.user_id == user_id).first()
    if profile is None:
        profile = Profile(
            user_id=user_id,
            degree="",
            semester=1,
            cgpa=None,
            nationality="",
            skills=[],
            interests=[],
            target_countries=[],
            documents_ready=[],
        )
        db.add(profile)
        db.commit()
        db.refresh(profile)

    profile_dict = {
        "degree": profile.degree,
        "semester": profile.semester,
        "cgpa": profile.cgpa,
        "nationality": profile.nationality,
        "skills": list(profile.skills or []),
        "interests": list(profile.interests or []),
        "target_countries": list(profile.target_countries or []),
        "documents_ready": list(profile.documents_ready or []),
    }
    uploaded_docs = get_user_document_metadata(db, user_id)

    opp_scope = db.query(Opportunity.url).filter(Opportunity.user_id == user_id)
    known_urls = {row[0] for row in opp_scope.all()}
    errors: list[str] = []
    found = 0
    added = 0
    searches_used = 0
    budget_exhausted = False

    try:
        remaining_today = get_remaining_daily_searches(db, user_id=user_id)
        allowed_searches = min(MAX_SEARCHES_PER_RUN, remaining_today)
        if allowed_searches == 0:
            errors.append("Daily Tavily search quota reached for this user or globally.")
        queries = build_search_queries(profile)[:allowed_searches]
        for query in queries:
            if added >= MAX_NEW_LISTINGS_PER_RUN or budget_exhausted:
                break
            searches_used += 1
            run.searches_used = searches_used
            db.commit()
            try:
                results = active_search(query)
            except Exception as exc:
                errors.append(f"Search failed ({query[:40]}): {exc}")
                continue

            for item in sort_results_preferring_official(results):
                if added >= MAX_NEW_LISTINGS_PER_RUN or budget_exhausted:
                    break
                url = str(item.get("url") or "").strip()
                if not url or url in known_urls:
                    continue
                if is_excluded_source_url(url):
                    continue
                found += 1
                known_urls.add(url)

                try:
                    html_or_text = active_fetch(url)
                    cleaned = strip_html_to_main_text(html_or_text)
                    from app.services.extractor import consume_daily_groq_tokens, estimate_tokens

                    consume_daily_groq_tokens(db, estimate_tokens(cleaned) + 600, user_id=user_id)
                    extracted = active_extract(text=cleaned, url=url)
                except DailyBudgetExhaustedError as exc:
                    errors.append(str(exc))
                    budget_exhausted = True
                    break
                except UnsafeURLError as exc:
                    errors.append(f"Blocked unsafe URL {url}: {exc}")
                    continue
                except Exception as exc:
                    errors.append(f"Failed listing {url}: {exc}")
                    continue

                is_specific, skip_reason = is_single_opportunity_listing(url, extracted.title)
                if not is_specific:
                    logger.info("Skipping non-specific listing %s: %s", url, skip_reason)
                    continue

                hs_only, hs_reason = is_high_school_only(
                    extracted.title,
                    extracted.eligibility.model_dump(mode="json"),
                )
                if hs_only:
                    logger.info("Skipping high-school-only listing %s: %s", url, hs_reason)
                    continue

                # Skip listings whose deadline has already passed (never store dead items)
                if extracted.deadline is not None and extracted.deadline < date.today():
                    logger.info("Skipping expired listing %s (deadline=%s)", url, extracted.deadline)
                    continue

                evaluated = evaluate_opportunity(
                    deadline=extracted.deadline,
                    eligibility_rules=extracted.eligibility.model_dump(mode="json"),
                    required_docs=extracted.required_docs,
                    opportunity_terms=extracted.skills_interests or [extracted.title, extracted.type],
                    profile=profile_dict,
                    title=extracted.title,
                    uploaded_docs=uploaded_docs,
                )

                opp = Opportunity(
                    user_id=user_id,
                    url=url,
                    title=extracted.title,
                    type=extracted.type,
                    deadline=extracted.deadline,
                    eligibility=extracted.eligibility.model_dump(mode="json"),
                    required_docs=extracted.required_docs,
                    fit=evaluated["fit"],
                    score=evaluated["score"],
                    status=evaluated["status"],
                )
                db.add(opp)
                db.commit()
                added += 1
                run.found = found
                run.added = added
                db.commit()

        # Gmail reading is owner-only and off by default; imap_reader also enforces ownership.
        if get_settings().imap_enabled:
            try:
                from app.services.imap_reader import process_forwarded_emails

                email_res = process_forwarded_emails(db, profile_dict, user_id=user_id)
                added += email_res["added"]
                found += email_res["added"]
                errors.extend(email_res["errors"])
            except Exception as exc:
                errors.append(f"IMAP reader error: {exc}")

        deduplicate_opportunities(db, user_id=user_id)
        _refresh_existing_opportunities(
            db, profile_dict, user_id=user_id, uploaded_docs=uploaded_docs
        )

        # v2 Feature 2: Send due email reminders (per-user, accepted + approved, idempotent)
        try:
            from app.services.email_service import send_due_email_reminders

            rem_res = send_due_email_reminders(db, user_id=user_id)
            errors.extend(rem_res["errors"])
        except Exception as exc:
            errors.append(f"Email reminder error: {exc}")
    finally:
        from sqlalchemy.exc import OperationalError

        try:
            run.found = found
            run.added = added
            run.searches_used = searches_used
            run.errors = errors
            run.status = "completed"
            run.finished_at = _utcnow()
            db.commit()
            db.refresh(run)
        except OperationalError:
            # Neon SSL connection dropped mid-run: roll back dead session and record
            # final status on a fresh connection so RunLog never stays stuck in "running".
            try:
                db.rollback()
            except Exception:
                pass
            from app.db import SessionLocal

            fresh = SessionLocal()
            try:
                fresh_run = fresh.query(RunLog).filter(RunLog.id == run_id).first()
                if fresh_run is not None:
                    fresh_run.found = found
                    fresh_run.added = added
                    fresh_run.searches_used = searches_used
                    fresh_run.errors = errors
                    fresh_run.status = "completed"
                    fresh_run.finished_at = _utcnow()
                    fresh.commit()
                    run = fresh_run
            finally:
                fresh.close()

    return run
