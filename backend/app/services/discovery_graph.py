"""LangGraph coordinator and specialist agents for opportunity discovery.

The graph follows the OppTracker workflow: coordinator -> scanner -> eligibility ->
scoring -> document readiness -> decision -> action, then follow-up and learning.
The nodes are deterministic specialists around the external tools; they do not each
make separate LLM calls. Listing extraction remains the one structured Groq call in
the scanner, and Google Calendar remains gated by the user's later approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import logging
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Opportunity, Profile, RunLog
from app.services.document_service import (
    evaluate_documents_readiness,
    get_user_document_metadata,
)
from app.services.extractor import (
    DailyBudgetExhaustedError,
    check_vague_eligibility,
    estimate_tokens,
    fetch_public_page,
    extract_opportunity_from_text,
    strip_html_to_main_text,
)
from app.services.pipeline import (
    EligibilityResult,
    check_eligibility,
    compute_days_left,
    compute_fit,
    decide_urgency_and_status,
)
from app.services.url_guard import UnsafeURLError

logger = logging.getLogger(__name__)


class DiscoveryState(TypedDict, total=False):
    """Serializable values passed between specialist nodes (no ORM objects)."""

    initialized: bool
    scan_complete: bool
    profile: dict[str, Any]
    uploaded_docs: list[dict[str, Any]]
    known_urls: list[str]
    queries: list[str]
    candidates: list[dict[str, Any]]
    candidate_index: int
    candidate: dict[str, Any]
    eligibility: dict[str, Any]
    days_left: int | None
    fit: float
    priority_score: float
    readiness: dict[str, Any]
    score: float
    urgency: str
    status: str
    errors: list[str]
    found: int
    added: int
    searches_used: int
    learning_nudge: float


@dataclass(frozen=True)
class DiscoveryContext:
    db: Session
    user_id: str
    run_id: str | None
    search_fn: Callable[[str], list[dict[str, Any]]]
    fetch_fn: Callable[[str], str]
    extract_fn: Callable[..., Any]
    max_searches: int
    max_new_listings: int
    initial_candidate: dict[str, Any] | None = None
    target_opportunity_id: str | None = None
    run_followup: bool = True


class CoordinatorAgent:
    """Prepare user-scoped context and route the specialists through each candidate."""

    def __init__(self, context: DiscoveryContext):
        self.context = context

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        if state.get("initialized"):
            return {}

        from app.services.daily_runner import (
            build_search_queries,
            get_remaining_daily_searches,
        )

        db = self.context.db
        user_id = self.context.user_id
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

        profile_data = {
            "degree": profile.degree,
            "semester": profile.semester,
            "cgpa": profile.cgpa,
            "nationality": profile.nationality,
            "skills": list(profile.skills or []),
            "interests": list(profile.interests or []),
            "target_countries": list(profile.target_countries or []),
            "documents_ready": list(profile.documents_ready or []),
        }
        existing = {
            row[0]
            for row in db.query(Opportunity.url)
            .filter(Opportunity.user_id == user_id)
            .all()
        }
        remaining = get_remaining_daily_searches(db, user_id=user_id)
        seeded_candidates = [self.context.initial_candidate] if self.context.initial_candidate else []
        return {
            "initialized": True,
            "scan_complete": bool(seeded_candidates),
            "profile": profile_data,
            "uploaded_docs": get_user_document_metadata(db, user_id),
            "known_urls": list(existing),
            "queries": (
                []
                if seeded_candidates
                else build_search_queries(profile)[: min(self.context.max_searches, remaining)]
            ),
            "candidates": seeded_candidates,
            "candidate_index": 0,
            "errors": [],
            "found": 0,
            "added": 0,
            "searches_used": 0,
        }


class OpportunityScannerAgent:
    """Search external sources and extract specific, current opportunity candidates."""

    def __init__(self, context: DiscoveryContext):
        self.context = context

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        from app.services.daily_runner import (
            is_excluded_source_url,
            is_high_school_only,
            is_single_opportunity_listing,
            sort_results_preferring_official,
        )
        from app.services.extractor import consume_daily_groq_tokens

        db = self.context.db
        run = (
            db.query(RunLog).filter(RunLog.id == self.context.run_id).first()
            if self.context.run_id
            else None
        )
        if self.context.run_id and run is None:
            raise ValueError(f"RunLog {self.context.run_id} not found")

        errors = list(state.get("errors") or [])
        known_urls = set(state.get("known_urls") or [])
        candidates: list[dict[str, Any]] = []
        searches_used = 0
        found = 0
        budget_exhausted = False

        if not state.get("queries"):
            errors.append("Daily Tavily search quota reached for this user or globally.")

        for query in state.get("queries") or []:
            if len(candidates) >= self.context.max_searches * 5 or budget_exhausted:
                break

            searches_used += 1
            if run is not None:
                run.searches_used = searches_used
                db.commit()
            try:
                results = self.context.search_fn(query)
            except Exception as exc:
                errors.append(f"Search failed ({query[:40]}): {exc}")
                continue

            for item in sort_results_preferring_official(results):
                if len(candidates) >= self.context.max_searches * 5 or budget_exhausted:
                    break
                url = str(item.get("url") or "").strip()
                if not url or url in known_urls:
                    continue
                if is_excluded_source_url(url):
                    continue
                if not url.startswith(("https://", "http://")):
                    continue
                known_urls.add(url)
                found += 1

                try:
                    html_or_text = self.context.fetch_fn(url)
                    cleaned = strip_html_to_main_text(html_or_text)
                    consume_daily_groq_tokens(
                        db,
                        estimate_tokens(cleaned) + 600,
                        user_id=self.context.user_id,
                    )
                    extracted = self.context.extract_fn(text=cleaned, url=url)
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

                is_specific, reason = is_single_opportunity_listing(url, extracted.title)
                if not is_specific:
                    logger.info("Skipping non-specific listing %s: %s", url, reason)
                    continue
                hs_only, hs_reason = is_high_school_only(
                    extracted.title,
                    extracted.eligibility.model_dump(mode="json"),
                )
                if hs_only:
                    logger.info("Skipping high-school-only listing %s: %s", url, hs_reason)
                    continue
                if extracted.deadline is not None and extracted.deadline < date.today():
                    logger.info("Skipping expired listing %s (deadline=%s)", url, extracted.deadline)
                    continue

                candidates.append(
                    {
                        "url": url,
                        "title": extracted.title,
                        "type": extracted.type,
                        "deadline": extracted.deadline,
                        "eligibility_rules": extracted.eligibility.model_dump(mode="json"),
                        "required_docs": list(extracted.required_docs),
                        "opportunity_terms": list(
                            extracted.skills_interests or [extracted.title, extracted.type]
                        ),
                    }
                )

        if run is not None:
            run.searches_used = searches_used
            db.commit()
        return {
            "scan_complete": True,
            "known_urls": list(known_urls),
            "candidates": candidates,
            "found": found,
            "searches_used": searches_used,
            "errors": errors,
        }


class EligibilityFilterAgent:
    """Drop clear eligibility mismatches and retain unclear cases for review."""

    def __init__(self, context: DiscoveryContext):
        self.context = context

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        from app.services.daily_runner import is_single_opportunity_listing

        candidate = (state.get("candidates") or [])[state.get("candidate_index", 0)]
        # The scanner checks source/title quality before passing a candidate here; this
        # second boundary also protects callers that seed the graph with a candidate.
        is_specific, reason = is_single_opportunity_listing(candidate["url"], candidate["title"])
        if not is_specific:
            logger.info("Eligibility input skipped by listing guard: %s", reason)
            return {
                "eligibility": {"eligible": False, "needs_review": False, "reasons": []},
                "candidate_index": state.get("candidate_index", 0) + 1,
            }

        def vague_checker(*, notes: str, profile: dict[str, Any]) -> str:
            if not get_settings().groq_api_key:
                return "unclear"
            try:
                consume_daily_groq_tokens(
                    self.context.db,
                    estimate_tokens(notes[:3000]) + 300,
                    user_id=self.context.user_id,
                )
                return check_vague_eligibility(notes, profile)
            except Exception as exc:
                logger.info("Vague eligibility check deferred to student review: %s", exc)
                return "unclear"

        result = check_eligibility(
            eligibility_rules=candidate["eligibility_rules"],
            profile=state["profile"],
            title=candidate["title"],
            vague_llm_checker=vague_checker,
        )
        update = {
            "candidate": candidate,
            "eligibility": {
                "eligible": result.eligible,
                "needs_review": result.needs_review,
                "reasons": result.reasons,
            },
        }
        if not result.eligible:
            update["candidate_index"] = state.get("candidate_index", 0) + 1
        return update


class PriorityScoringAgent:
    """Calculate deadline proximity and profile fit for a candidate."""

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        candidate = state["candidate"]
        days_left = compute_days_left(candidate["deadline"])
        fit = compute_fit(
            opportunity_terms=candidate["opportunity_terms"],
            profile_skills=list(state["profile"].get("skills") or []),
            profile_interests=list(state["profile"].get("interests") or []),
            nudge=float(state.get("learning_nudge", 0.0)),
        )
        # Readiness adds the final 20 points after the document specialist runs.
        deadline_component = (
            max(0.0, 1.0 - days_left / 60.0)
            if days_left is not None and days_left >= 0
            else 0.0
        )
        priority_score = round(40.0 * deadline_component + 40.0 * fit, 2)
        return {"days_left": days_left, "fit": fit, "priority_score": priority_score}


class DocumentReadinessAgent:
    """Compare required documents with uploaded-file metadata and checklist state."""

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        candidate = state["candidate"]
        uploaded_docs = list(state.get("uploaded_docs") or [])
        if not uploaded_docs and state["profile"].get("documents_ready"):
            ready = {
                str(doc).strip().lower()
                for doc in state["profile"].get("documents_ready") or []
            }
            missing = [
                doc for doc in candidate["required_docs"] if str(doc).strip().lower() not in ready
            ]
            readiness = {
                "missing": missing,
                "unreadable": [],
                "expired": [],
                "needs_review": False,
            }
        else:
            readiness = evaluate_documents_readiness(
                candidate["required_docs"],
                uploaded_docs,
                eligibility_notes=str(candidate["eligibility_rules"].get("notes") or ""),
            )

        readiness["missing_all"] = list(
            dict.fromkeys(
                [
                    *readiness["missing"],
                    *readiness["unreadable"],
                    *readiness["expired"],
                ]
            )
        )
        return {"readiness": readiness}


class DecisionAgent:
    """Combine eligibility, score, deadline and readiness into the shortlist decision."""

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        candidate = state["candidate"]
        eligibility_data = state["eligibility"]
        eligibility = EligibilityResult(
            eligible=bool(eligibility_data["eligible"]),
            needs_review=bool(eligibility_data["needs_review"]),
            reasons=list(eligibility_data.get("reasons") or []),
        )
        readiness = state["readiness"]
        required_docs = candidate["required_docs"]
        readiness_points = (
            20.0
            if not required_docs
            else 20.0
            * max(0.0, 1.0 - len(readiness["missing_all"]) / len(required_docs))
        )
        score = round(float(state.get("priority_score", 0.0)) + readiness_points, 2)
        urgency, status = decide_urgency_and_status(
            state.get("days_left"),
            list(readiness["missing_all"]),
            eligibility,
            current_status=candidate.get("current_status"),
            readiness_needs_review=bool(readiness.get("needs_review")),
        )
        return {"score": score, "urgency": urgency, "status": status}


class ActionAgent:
    """Write the approved discovery result to the tracker, leaving calendar actions gated."""

    def __init__(self, context: DiscoveryContext):
        self.context = context

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        db = self.context.db
        candidate = state["candidate"]
        opportunity = None
        if self.context.target_opportunity_id:
            opportunity = (
                db.query(Opportunity)
                .filter(
                    Opportunity.id == self.context.target_opportunity_id,
                    Opportunity.user_id == self.context.user_id,
                )
                .first()
            )
            if opportunity is None:
                raise ValueError("Opportunity not found for action specialist")
            opportunity.deadline = candidate["deadline"]
            opportunity.eligibility = candidate["eligibility_rules"]
            opportunity.required_docs = candidate["required_docs"]
            opportunity.is_favorite = bool(candidate.get("is_favorite", opportunity.is_favorite))
            opportunity.application_stage = candidate.get(
                "application_stage", opportunity.application_stage
            )
            opportunity.notes = candidate.get("notes", opportunity.notes or "")
            opportunity.preparation_seconds = int(
                candidate.get("preparation_seconds", opportunity.preparation_seconds or 0)
            )
            if candidate.get("source_checked_at") is not None:
                opportunity.source_checked_at = candidate["source_checked_at"]
        else:
            opportunity = Opportunity(
                user_id=self.context.user_id,
                url=candidate["url"],
                title=candidate["title"],
                type=candidate["type"],
                deadline=candidate["deadline"],
                eligibility=candidate["eligibility_rules"],
                required_docs=candidate["required_docs"],
                fit=state["fit"],
                score=state["score"],
                status=state["status"],
                source_checked_at=datetime.now(timezone.utc),
            )
            db.add(opportunity)
        opportunity.fit = state["fit"]
        opportunity.score = state["score"]
        opportunity.status = state["status"]
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            errors = list(state.get("errors") or [])
            errors.append(f"Skipped duplicate listing: {candidate['url']}")
            return {"candidate_index": state.get("candidate_index", 0) + 1, "errors": errors}

        db.refresh(opportunity)
        added = int(state.get("added", 0))
        if not self.context.target_opportunity_id:
            added += 1
        run = (
            db.query(RunLog).filter(RunLog.id == self.context.run_id).first()
            if self.context.run_id
            else None
        )
        if run is not None:
            run.found = int(state.get("found", 0))
            run.added = added
            db.commit()

        if opportunity.status == "accepted" and opportunity.deadline is not None:
            from app.models import User
            from app.routes.actions import ensure_pending_action_for_opportunity

            user = db.query(User).filter(User.id == self.context.user_id).first()
            if user is not None:
                ensure_pending_action_for_opportunity(db, user, opportunity)
                db.commit()
        return {"candidate_index": state.get("candidate_index", 0) + 1, "added": added}


class FollowUpLearningAgent:
    """Refresh existing decisions, deduplicate results, ingest mail and send reminders."""

    def __init__(self, context: DiscoveryContext):
        self.context = context

    def __call__(self, state: DiscoveryState) -> dict[str, Any]:
        from app.services.daily_runner import (
            _refresh_existing_opportunities,
            deduplicate_opportunities,
        )
        from app.services.pipeline import compute_learning_nudge

        db = self.context.db
        user_id = self.context.user_id
        errors = list(state.get("errors") or [])

        if get_settings().imap_enabled:
            try:
                from app.services.imap_reader import process_forwarded_emails

                result = process_forwarded_emails(
                    db,
                    state["profile"],
                    user_id=user_id,
                )
                errors.extend(result.get("errors") or [])
            except Exception as exc:
                errors.append(f"IMAP reader error: {exc}")

        deduplicate_opportunities(db, user_id=user_id)
        opportunities = db.query(Opportunity).filter(Opportunity.user_id == user_id).all()
        accepted_count = sum(1 for opportunity in opportunities if opportunity.status == "accepted")
        skipped_count = sum(1 for opportunity in opportunities if opportunity.status == "skipped")
        learning_nudge = compute_learning_nudge(accepted_count, skipped_count)
        today = date.today()
        source_candidates = (
            db.query(Opportunity)
            .filter(
                Opportunity.user_id == user_id,
                Opportunity.deadline.is_not(None),
                Opportunity.deadline >= today,
                Opportunity.deadline <= today + timedelta(days=7),
                Opportunity.url.like("http%"),
            )
            .order_by(Opportunity.deadline.asc())
            .limit(12)
            .all()
        )
        checked_count = 0
        for opportunity in source_candidates:
            checked_at = opportunity.source_checked_at
            if checked_at is not None:
                if checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - checked_at < timedelta(hours=20):
                    continue
            try:
                page = self.context.fetch_fn(opportunity.url)
                text = strip_html_to_main_text(page)
                token_estimate = estimate_tokens(text) + 600
                consume_daily_groq_tokens(db, token_estimate, user_id=user_id)
                extracted = self.context.extract_fn(text=text, url=opportunity.url)
                refreshed_candidate = {
                    "url": opportunity.url,
                    "title": extracted.title,
                    "type": extracted.type,
                    "deadline": extracted.deadline,
                    "eligibility_rules": extracted.eligibility.model_dump(mode="json"),
                    "required_docs": list(extracted.required_docs),
                    "opportunity_terms": list(extracted.skills_interests or [extracted.title, extracted.type]),
                    "current_status": opportunity.status,
                    "is_favorite": opportunity.is_favorite,
                    "application_stage": opportunity.application_stage,
                    "notes": opportunity.notes,
                    "preparation_seconds": opportunity.preparation_seconds,
                    "source_checked_at": datetime.now(timezone.utc),
                }
                refreshed_state = run_candidate_graph(
                    db,
                    user_id=user_id,
                    candidate=refreshed_candidate,
                    target_opportunity_id=opportunity.id,
                )
                if not refreshed_state.get("eligibility", {}).get("eligible", True):
                    db.refresh(opportunity)
                    opportunity.deadline = extracted.deadline
                    opportunity.eligibility = extracted.eligibility.model_dump(mode="json")
                    opportunity.required_docs = list(extracted.required_docs)
                    if opportunity.status not in {"accepted", "skipped"}:
                        opportunity.status = "closed"
                    opportunity.source_checked_at = datetime.now(timezone.utc)
                    db.commit()
                checked_count += 1
            except DailyBudgetExhaustedError as exc:
                errors.append(str(exc))
                break
            except Exception as exc:
                opportunity.source_checked_at = datetime.now(timezone.utc)
                db.commit()
                errors.append(f"Source re-check failed ({opportunity.title[:50]}): {exc}")

        _refresh_existing_opportunities(
            db,
            state["profile"],
            user_id=user_id,
            uploaded_docs=list(state.get("uploaded_docs") or []),
        )

        try:
            from app.services.email_service import send_due_email_reminders

            reminder_result = send_due_email_reminders(db, user_id=user_id)
            errors.extend(reminder_result.get("errors") or [])
        except Exception as exc:
            errors.append(f"Email reminder error: {exc}")

        return {
            "learning_nudge": learning_nudge,
            "errors": errors,
            "found": int(state.get("found", 0)),
            "added": int(state.get("added", 0)),
            "searches_used": int(state.get("searches_used", 0)),
            "sources_rechecked": checked_count,
        }


def build_discovery_graph(context: DiscoveryContext):
    """Build the per-run LangGraph coordinator and its seven specialist agents."""
    builder = StateGraph(DiscoveryState)
    builder.add_node("coordinator", CoordinatorAgent(context))
    builder.add_node("opportunity_scanner", OpportunityScannerAgent(context))
    builder.add_node("eligibility_filter", EligibilityFilterAgent(context))
    builder.add_node("priority_scoring", PriorityScoringAgent())
    builder.add_node("document_readiness", DocumentReadinessAgent())
    builder.add_node("decision", DecisionAgent())
    builder.add_node("action", ActionAgent(context))
    builder.add_node("follow_up_learning", FollowUpLearningAgent(context))

    def route_coordinator(state: DiscoveryState) -> str:
        if not state.get("scan_complete"):
            return "opportunity_scanner"
        if state.get("added", 0) >= context.max_new_listings:
            return "follow_up_learning"
        if state.get("candidate_index", 0) < len(state.get("candidates") or []):
            return "eligibility_filter"
        return "follow_up_learning" if context.run_followup else "end"

    def route_eligibility(state: DiscoveryState) -> str:
        return "priority_scoring" if state.get("eligibility", {}).get("eligible") else "coordinator"

    builder.add_edge(START, "coordinator")
    builder.add_conditional_edges(
        "coordinator",
        route_coordinator,
        {
            "opportunity_scanner": "opportunity_scanner",
            "eligibility_filter": "eligibility_filter",
            "follow_up_learning": "follow_up_learning",
            "end": END,
        },
    )
    builder.add_edge("opportunity_scanner", "coordinator")
    builder.add_conditional_edges(
        "eligibility_filter",
        route_eligibility,
        {"priority_scoring": "priority_scoring", "coordinator": "coordinator"},
    )
    builder.add_edge("priority_scoring", "document_readiness")
    builder.add_edge("document_readiness", "decision")
    builder.add_edge("decision", "action")
    builder.add_edge("action", "coordinator")
    builder.add_edge("follow_up_learning", END)
    return builder.compile()


def run_discovery_graph(
    db: Session,
    run_id: str | None,
    *,
    user_id: str,
    search_fn: Callable[[str], list[dict[str, Any]]] | None = None,
    fetch_fn: Callable[[str], str] | None = None,
    extract_fn: Callable[..., Any] | None = None,
    max_searches: int = 8,
    max_new_listings: int = 20,
    initial_candidate: dict[str, Any] | None = None,
    target_opportunity_id: str | None = None,
    run_followup: bool = True,
) -> DiscoveryState:
    """Run a user-scoped discovery workflow through all LangGraph specialists."""
    from app.services.daily_runner import tavily_search

    if run_id:
        run = db.query(RunLog).filter(RunLog.id == run_id).first()
        if run is None:
            raise ValueError(f"RunLog {run_id} not found")
        if run.user_id != user_id:
            raise ValueError("Run does not belong to this user")

    context = DiscoveryContext(
        db=db,
        user_id=user_id,
        run_id=run_id,
        search_fn=search_fn or tavily_search,
        fetch_fn=fetch_fn or fetch_public_page,
        extract_fn=extract_fn or extract_opportunity_from_text,
        max_searches=max_searches,
        max_new_listings=max_new_listings,
        initial_candidate=initial_candidate,
        target_opportunity_id=target_opportunity_id,
        run_followup=run_followup,
    )
    return build_discovery_graph(context).invoke({})


def run_candidate_graph(
    db: Session,
    *,
    user_id: str,
    candidate: dict[str, Any],
    target_opportunity_id: str | None = None,
) -> DiscoveryState:
    """Route a pasted or edited listing through the same specialist nodes."""
    return run_discovery_graph(
        db,
        None,
        user_id=user_id,
        initial_candidate=candidate,
        target_opportunity_id=target_opportunity_id,
        run_followup=False,
        max_searches=0,
    )
