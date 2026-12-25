"""Deterministic pipeline nodes: Eligibility, Readiness, Scoring, Decision, Follow-up."""

from dataclasses import dataclass
from datetime import date
import re
from typing import Any


@dataclass(frozen=True)
class EligibilityResult:
    eligible: bool
    needs_review: bool
    reasons: list[str]


def _norm(value: str) -> str:
    return value.strip().lower()


def compute_days_left(deadline: date | None, today: date | None = None) -> int | None:
    if deadline is None:
        return None
    ref = today or date.today()
    return (deadline - ref).days


def check_readiness(required_docs: list[str], documents_ready: list[str]) -> list[str]:
    """Return required documents that are missing from the profile checklist."""
    ready_set = {_norm(doc) for doc in documents_ready if doc.strip()}
    missing: list[str] = []
    seen: set[str] = set()
    for doc in required_docs:
        key = _norm(doc)
        if not key or key in seen:
            continue
        seen.add(key)
        if key not in ready_set:
            missing.append(doc.strip())
    return missing


_DEGREE_EQUIVALENTS: tuple[set[str], ...] = (
    {"bs", "b.s.", "bsc", "b.sc.", "bachelor", "bachelor's", "bachelors", "undergraduate", "undergrad"},
    {"ms", "m.s.", "msc", "m.sc.", "master", "master's", "masters", "graduate", "postgraduate"},
    {"phd", "ph.d.", "doctorate", "doctoral"},
)


def _has_whole_term(text: str, term: str) -> bool:
    """Match a degree term as a whole word/token (so 'bs' never matches 'mbbs')."""
    if not text or not term:
        return False
    pattern = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
    return re.search(pattern, text) is not None


def _degrees_match(student_degree: str, allowed_degree: str) -> bool:
    s = _norm(student_degree)
    a = _norm(allowed_degree)
    if not s or not a:
        return False
    if _has_whole_term(s, a) or _has_whole_term(a, s):
        return True
    for group in _DEGREE_EQUIVALENTS:
        s_has = any(_has_whole_term(s, token) for token in group)
        a_has = any(_has_whole_term(a, token) for token in group)
        if s_has and a_has:
            return True
    return False


def check_eligibility(
    eligibility_rules: dict[str, Any],
    profile: dict[str, Any],
    vague_llm_checker=None,
) -> EligibilityResult:
    """Check degree, CGPA, nationality, and country in code.

    Rule from SPEC.md: unclear = `needs_review`, never dropped silently.
    Only call `vague_llm_checker` when free-text `notes` exist.
    """
    reasons: list[str] = []
    needs_review = False
    eligible = True

    # 1. Degree
    allowed_degrees = [_norm(d) for d in (eligibility_rules.get("degrees") or []) if str(d).strip()]
    student_degree = _norm(str(profile.get("degree") or ""))
    if allowed_degrees:
        if not student_degree:
            needs_review = True
            reasons.append("Profile degree missing; cannot verify degree requirement.")
        elif not any(_degrees_match(student_degree, d) for d in allowed_degrees):
            eligible = False
            reasons.append(f"Degree '{profile.get('degree')}' does not match {allowed_degrees}.")

    # 2. CGPA
    min_cgpa = eligibility_rules.get("min_cgpa")
    student_cgpa = profile.get("cgpa")
    if min_cgpa is not None:
        if student_cgpa is None:
            needs_review = True
            reasons.append("Profile CGPA missing; cannot verify minimum CGPA.")
        elif float(student_cgpa) < float(min_cgpa):
            eligible = False
            reasons.append(f"CGPA {student_cgpa} is below minimum {min_cgpa}.")

    # 3. Nationality
    allowed_nationalities = [
        _norm(n) for n in (eligibility_rules.get("nationalities") or []) if str(n).strip()
    ]
    student_nationality = _norm(str(profile.get("nationality") or ""))
    if allowed_nationalities and "all" not in allowed_nationalities and "any" not in allowed_nationalities:
        if not student_nationality:
            needs_review = True
            reasons.append("Profile nationality missing; cannot verify nationality rule.")
        elif student_nationality not in allowed_nationalities:
            eligible = False
            reasons.append(
                f"Nationality '{profile.get('nationality')}' not in {allowed_nationalities}."
            )

    # 4. Target country
    opp_country = _norm(str(eligibility_rules.get("country") or ""))
    target_countries = [_norm(c) for c in (profile.get("target_countries") or []) if str(c).strip()]
    if opp_country and opp_country not in {"remote", "online", "global", "any"}:
        if not target_countries:
            needs_review = True
            reasons.append("Profile target countries empty; cannot verify country preference.")
        elif opp_country not in target_countries:
            needs_review = True
            reasons.append(
                f"Country '{eligibility_rules.get('country')}' is outside target countries."
            )

    # 5. Optional vague wording check via LLM (only when notes are present)
    notes = str(eligibility_rules.get("notes") or "").strip()
    if notes:
        if vague_llm_checker is not None:
            # Never send name, contact details, or documents — only needed profile fields.
            minimal_profile = {
                "degree": profile.get("degree"),
                "semester": profile.get("semester"),
                "cgpa": profile.get("cgpa"),
                "nationality": profile.get("nationality"),
            }
            verdict = vague_llm_checker(notes=notes, profile=minimal_profile)
            if verdict == "ineligible":
                eligible = False
                reasons.append(f"LLM flagged vague rule as ineligible: {notes}")
            elif verdict == "unclear":
                needs_review = True
                reasons.append(f"Unclear eligibility wording: {notes}")
        else:
            needs_review = True
            reasons.append(f"Manual review needed for eligibility note: {notes}")

    if not eligible:
        return EligibilityResult(eligible=False, needs_review=False, reasons=reasons)
    return EligibilityResult(eligible=True, needs_review=needs_review, reasons=reasons)


def compute_fit(
    opportunity_terms: list[str],
    profile_skills: list[str],
    profile_interests: list[str],
    nudge: float = 0.0,
) -> float:
    """Compute skills/interests overlap in [0.0, 1.0], plus optional learning nudge."""
    opp_set = {_norm(t) for t in opportunity_terms if t.strip()}
    user_set = {_norm(t) for t in (profile_skills + profile_interests) if t.strip()}
    if not opp_set or not user_set:
        base = 0.0
    else:
        overlap = len(opp_set & user_set)
        base = overlap / len(opp_set)
    return round(max(0.0, min(1.0, base + nudge)), 4)


def compute_score(
    days_left: int | None,
    fit: float,
    required_docs: list[str],
    missing_docs: list[str],
) -> float:
    """SPEC formula:
    40 * max(0, 1 - days/60) + 40 * fit + 20 * (1 - missing/required)
    """
    if days_left is None or days_left < 0:
        deadline_component = 0.0
    else:
        deadline_component = max(0.0, 1.0 - (days_left / 60.0))

    fit_clamped = max(0.0, min(1.0, fit))

    if not required_docs:
        readiness_component = 1.0
    else:
        readiness_component = max(0.0, 1.0 - (len(missing_docs) / len(required_docs)))

    score = 40.0 * deadline_component + 40.0 * fit_clamped + 20.0 * readiness_component
    return round(score, 2)


def decide_urgency_and_status(
    days_left: int | None,
    missing_docs: list[str],
    eligibility: EligibilityResult,
    current_status: str | None = None,
) -> tuple[str, str]:
    """Return `(urgency, status)`.

    - Passed deadline → urgency='closed', status='closed'
    - Unclear eligibility or missing deadline → status='needs_review' (unless already accepted/skipped)
    - Urgent if days_left <= 7 or a document is missing; else watchlist
    """
    if days_left is not None and days_left < 0:
        return "closed", "closed"

    is_urgent = (days_left is not None and days_left <= 7) or bool(missing_docs)
    urgency = "urgent" if is_urgent else "watchlist"

    if current_status in {"accepted", "skipped"}:
        return urgency, current_status

    if not eligibility.eligible:
        return "closed", "closed"
    if eligibility.needs_review or days_left is None:
        return urgency, "needs_review"
    return urgency, "new"


def evaluate_opportunity(
    *,
    deadline: date | None,
    eligibility_rules: dict[str, Any],
    required_docs: list[str],
    opportunity_terms: list[str],
    profile: dict[str, Any],
    current_status: str | None = None,
    fit_nudge: float = 0.0,
    today: date | None = None,
    vague_llm_checker=None,
) -> dict[str, Any]:
    """Run Eligibility → Readiness → Scoring → Decision deterministically."""
    days_left = compute_days_left(deadline, today=today)
    eligibility = check_eligibility(
        eligibility_rules=eligibility_rules,
        profile=profile,
        vague_llm_checker=vague_llm_checker,
    )
    missing_docs = check_readiness(required_docs, list(profile.get("documents_ready") or []))
    fit = compute_fit(
        opportunity_terms=opportunity_terms,
        profile_skills=list(profile.get("skills") or []),
        profile_interests=list(profile.get("interests") or []),
        nudge=fit_nudge,
    )
    score = compute_score(
        days_left=days_left,
        fit=fit,
        required_docs=required_docs,
        missing_docs=missing_docs,
    )
    urgency, status = decide_urgency_and_status(
        days_left=days_left,
        missing_docs=missing_docs,
        eligibility=eligibility,
        current_status=current_status,
    )
    return {
        "days_left": days_left,
        "eligibility_result": eligibility,
        "missing_docs": missing_docs,
        "fit": fit,
        "score": score,
        "urgency": urgency,
        "status": status,
    }


def compute_learning_nudge(accepted_count: int, skipped_count: int) -> float:
    """Small bounded fit nudge from historical accept/skip feedback (-0.10 to +0.10)."""
    total = accepted_count + skipped_count
    if total == 0:
        return 0.0
    raw = (accepted_count - skipped_count) / total * 0.10
    return round(max(-0.10, min(0.10, raw)), 4)
