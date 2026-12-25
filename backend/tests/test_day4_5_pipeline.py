"""Unit tests for Days 4-5: Eligibility, Scoring, Readiness, Decision, and Learning."""

from datetime import date, timedelta

import pytest

from app.services.pipeline import (
    check_eligibility,
    check_readiness,
    compute_fit,
    compute_learning_nudge,
    compute_score,
    evaluate_opportunity,
)


def _sample_profile() -> dict:
    return {
        "degree": "BS Computer Science",
        "semester": 5,
        "cgpa": 3.6,
        "nationality": "Pakistan",
        "skills": ["Python", "FastAPI", "React"],
        "interests": ["AI", "Research"],
        "target_countries": ["Germany", "UK"],
        "documents_ready": ["CV", "Transcript"],
    }


def test_readiness_subtracts_ready_documents_case_insensitively():
    missing = check_readiness(
        required_docs=["cv", "Transcript", "SOP", "LOR"],
        documents_ready=["CV", "transcript"],
    )
    assert missing == ["SOP", "LOR"]


def test_scoring_formula_exact_values():
    # days_left=30 → 40 * (1 - 30/60) = 20
    # fit=0.5 → 40 * 0.5 = 20
    # required=4, missing=2 → 20 * (1 - 2/4) = 10
    # total = 50
    score = compute_score(
        days_left=30,
        fit=0.5,
        required_docs=["cv", "transcript", "sop", "lor"],
        missing_docs=["sop", "lor"],
    )
    assert score == pytest.approx(50.0, abs=0.01)


def test_scoring_no_deadline_and_expired():
    no_deadline = compute_score(days_left=None, fit=1.0, required_docs=["cv"], missing_docs=[])
    assert no_deadline == pytest.approx(60.0, abs=0.01)  # 0 + 40 + 20

    expired = compute_score(days_left=-5, fit=1.0, required_docs=["cv"], missing_docs=[])
    assert expired == pytest.approx(60.0, abs=0.01)  # deadline component clamped at 0


def test_eligibility_eligible_ineligible_and_needs_review():
    profile = _sample_profile()

    ok = check_eligibility(
        {"degrees": ["Computer Science"], "min_cgpa": 3.2, "nationalities": ["Pakistan"], "country": "Germany"},
        profile,
    )
    assert ok.eligible is True
    assert ok.needs_review is False

    low_cgpa = check_eligibility({"min_cgpa": 3.8}, profile)
    assert low_cgpa.eligible is False
    assert low_cgpa.needs_review is False

    # Vague wording without LLM checker → needs_review, never dropped
    vague = check_eligibility({"notes": "Strong leadership potential preferred"}, profile)
    assert vague.eligible is True
    assert vague.needs_review is True


def test_evaluate_opportunity_no_deadline_is_needs_review():
    res = evaluate_opportunity(
        deadline=None,
        eligibility_rules={"country": "Germany"},
        required_docs=["CV"],
        opportunity_terms=["Python", "AI"],
        profile=_sample_profile(),
        today=date(2026, 12, 22),
    )
    assert res["days_left"] is None
    assert res["status"] == "needs_review"
    assert res["urgency"] == "watchlist"


def test_evaluate_opportunity_expired_is_closed():
    res = evaluate_opportunity(
        deadline=date(2026, 12, 20),
        eligibility_rules={"country": "Germany"},
        required_docs=["CV"],
        opportunity_terms=["Python"],
        profile=_sample_profile(),
        today=date(2026, 12, 22),
    )
    assert res["days_left"] == -2
    assert res["status"] == "closed"
    assert res["urgency"] == "closed"


def test_evaluate_opportunity_urgent_within_7_days_or_missing_doc():
    today = date(2026, 12, 22)
    soon = evaluate_opportunity(
        deadline=today + timedelta(days=5),
        eligibility_rules={"country": "Germany"},
        required_docs=["CV"],
        opportunity_terms=["Python"],
        profile=_sample_profile(),
        today=today,
    )
    assert soon["urgency"] == "urgent"
    assert soon["status"] == "new"

    missing_doc = evaluate_opportunity(
        deadline=today + timedelta(days=30),
        eligibility_rules={"country": "Germany"},
        required_docs=["CV", "SOP"],
        opportunity_terms=["Python"],
        profile=_sample_profile(),
        today=today,
    )
    assert missing_doc["urgency"] == "urgent"
    assert missing_doc["missing_docs"] == ["SOP"]


def test_fit_and_learning_nudge():
    base = compute_fit(["Python", "Rust"], ["Python"], ["AI"])
    assert base == pytest.approx(0.5, abs=0.001)

    nudge_up = compute_learning_nudge(accepted_count=4, skipped_count=0)
    assert nudge_up == pytest.approx(0.10, abs=0.001)

    nudge_down = compute_learning_nudge(accepted_count=0, skipped_count=4)
    assert nudge_down == pytest.approx(-0.10, abs=0.001)


def test_cern_degree_matching_and_six_semesters_rule():
    profile = _sample_profile()  # BS Computer Science, semester=5, Switzerland not in targets
    profile["target_countries"] = ["Switzerland", "Germany"]

    res = evaluate_opportunity(
        deadline=date(2027, 1, 21),
        eligibility_rules={
            "degrees": ["Bachelor", "Master"],
            "country": "Switzerland",
            "notes": "Must have completed at least 6 semesters of full-time university studies by summer.",
        },
        required_docs=["CV", "Transcript"],
        opportunity_terms=["Python", "AI"],
        profile=profile,
        today=date(2026, 12, 25),
    )
    # Must NOT be marked closed/dropped — degree matches via equivalence, semester rule goes to needs_review
    assert res["eligibility_result"].eligible is True
    assert res["eligibility_result"].needs_review is True
    assert res["status"] == "needs_review"
    assert any("6 semesters" in r for r in res["eligibility_result"].reasons)


def test_degree_matching_is_whole_word_bs_does_not_match_mbbs():
    profile = _sample_profile()
    profile["degree"] = "MBBS"

    res = check_eligibility(
        {"degrees": ["BS"]},
        profile,
    )
    assert res.eligible is False
    assert res.needs_review is False

    # Reverse direction: student has BS, programme requires MBBS
    profile_bs = _sample_profile()
    profile_bs["degree"] = "BS Computer Science"
    res_rev = check_eligibility(
        {"degrees": ["MBBS"]},
        profile_bs,
    )
    assert res_rev.eligible is False
    assert res_rev.needs_review is False


