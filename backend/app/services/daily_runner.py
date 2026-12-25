"""Tavily search and background daily opportunity discovery runner."""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Opportunity, Profile, RunLog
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
MAX_NEW_LISTINGS_PER_RUN = 20
STALE_RUN_TIMEOUT = timedelta(minutes=30)

# Known aggregator/blog hosts that should be deprioritized when an official or ATS link exists.
_BLOG_AGGREGATOR_HOSTS = (
    "scholarshipclaude.com",
    "scholarshipunion.com",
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


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def find_active_run(db: Session, now: datetime | None = None) -> RunLog | None:
    """Return an active RunLog if one started within the last 30 minutes and hasn't finished."""
    ref = _as_utc(now or _utcnow())
    candidate = (
        db.query(RunLog)
        .filter(RunLog.finished_at.is_(None))
        .order_by(RunLog.started_at.desc())
        .first()
    )
    if candidate is None:
        return None
    if ref - _as_utc(candidate.started_at) > STALE_RUN_TIMEOUT:
        return None  # Older than 30 min → treated as dead
    return candidate


def build_search_queries(profile: Profile) -> list[str]:
    """Build at most 8 focused discovery queries from non-sensitive profile fields."""
    degree = profile.degree or "undergraduate computer science"
    countries = list(profile.target_countries or [])[:2]
    country_hint = f" {' '.join(countries)}" if countries else ""
    interest_hint = " ".join(list(profile.interests or [])[:2])
    skill_hint = " ".join(list(profile.skills or [])[:2])

    queries = [
        f"fully funded scholarship {degree}{country_hint} 2027 deadline",
        f"research internship {degree} {interest_hint}{country_hint} apply",
        f"undergraduate research programme {skill_hint}{country_hint} 2027",
        f"fully funded exchange program {degree}{country_hint} applications open",
        f"summer internship {skill_hint} international students 2027",
        f"global fellowship scholarship {interest_hint} deadline 2027",
        f"paid research fellowship {degree} remote OR{country_hint}",
        f"funded summer school {interest_hint} students apply 2027",
    ]
    return [q.strip() for q in queries[:MAX_SEARCHES_PER_RUN]]


def tavily_search(query: str, max_results: int = 5) -> list[dict[str, Any]]:
    """Search the web via Tavily API (never called with write tools)."""
    settings = get_settings()
    if not settings.tavily_api_key:
        raise RuntimeError("TAVILY_API_KEY is not configured.")
    from tavily import TavilyClient

    client = TavilyClient(api_key=settings.tavily_api_key)
    response = client.search(query=query, max_results=max_results, search_depth="basic")
    return list(response.get("results") or [])


def _refresh_existing_opportunities(db: Session, profile_dict: dict[str, Any]) -> None:
    """Follow-up & Learning node: refresh scores, close expired items, apply feedback nudge."""
    all_opps = db.query(Opportunity).all()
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
        )
        opp.fit = evaluated["fit"]
        opp.score = evaluated["score"]
        if evaluated["status"] == "closed":
            opp.status = "closed"
    db.commit()


def execute_daily_run(
    db: Session,
    run_id: str,
    *,
    search_fn=None,
    fetch_fn=None,
    extract_fn=None,
) -> RunLog:
    """Execute one daily discovery run bounded by 8 searches and 20 new listings."""
    run = db.query(RunLog).filter(RunLog.id == run_id).first()
    if run is None:
        raise ValueError(f"RunLog {run_id} not found")

    active_search = search_fn or tavily_search
    active_fetch = fetch_fn or fetch_public_page
    active_extract = extract_fn or extract_opportunity_from_text

    profile = db.query(Profile).first()
    if profile is None:
        profile = Profile(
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

    known_urls = {row[0] for row in db.query(Opportunity.url).all()}
    errors: list[str] = []
    found = 0
    added = 0
    budget_exhausted = False

    try:
        queries = build_search_queries(profile)[:MAX_SEARCHES_PER_RUN]
        for query in queries:
            if added >= MAX_NEW_LISTINGS_PER_RUN or budget_exhausted:
                break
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
                found += 1
                known_urls.add(url)

                try:
                    html_or_text = active_fetch(url)
                    cleaned = strip_html_to_main_text(html_or_text)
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

                evaluated = evaluate_opportunity(
                    deadline=extracted.deadline,
                    eligibility_rules=extracted.eligibility.model_dump(mode="json"),
                    required_docs=extracted.required_docs,
                    opportunity_terms=extracted.skills_interests or [extracted.title, extracted.type],
                    profile=profile_dict,
                )

                opp = Opportunity(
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

        _refresh_existing_opportunities(db, profile_dict)
    finally:
        run.found = found
        run.added = added
        run.errors = errors
        run.finished_at = _utcnow()
        db.commit()
        db.refresh(run)

    return run
