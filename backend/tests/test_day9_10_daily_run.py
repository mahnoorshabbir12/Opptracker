"""Tests for Days 9-10: Tavily daily runner, cron secret auth, concurrency lock, stale run recovery."""

from datetime import datetime, timedelta, timezone

from app.models import Opportunity, RunLog
from app.schemas import ExtractedOpportunity
from app.services.daily_runner import (
    MAX_NEW_LISTINGS_PER_RUN,
    MAX_SEARCHES_PER_RUN,
    execute_daily_run,
    find_active_run,
)


def test_internal_daily_requires_cron_secret(client):
    assert client.post("/internal/daily").status_code == 401
    assert client.post("/internal/daily", headers={"X-Cron-Secret": "wrong"}).status_code == 401
    assert client.get("/internal/daily/status").status_code == 401


def test_internal_daily_rejects_concurrent_run_and_recovers_stale_run(client, db_session, monkeypatch):
    import app.routes.internal as internal_routes
    from tests.helpers import make_owner

    make_owner(db_session)

    # Prevent background thread from writing to SQLite memory session after test triggers
    monkeypatch.setattr(internal_routes, "_run_daily_in_background", lambda run_id, user_id: None)

    headers = {"X-Cron-Secret": "test-cron-secret"}
    first = client.post("/internal/daily", headers=headers)
    assert first.status_code == 202
    assert first.json()["data"]["status"] == "running"

    second = client.post("/internal/daily", headers=headers)
    assert second.status_code == 409

    status_res = client.get("/internal/daily/status", headers=headers)
    assert status_res.status_code == 200
    assert status_res.json()["data"]["status"] == "running"

    # Age the run beyond 30 minutes → counts as dead, new run allowed
    run = db_session.query(RunLog).first()
    run.started_at = datetime.now(timezone.utc) - timedelta(minutes=31)
    db_session.commit()
    assert find_active_run(db_session) is None

    third = client.post("/internal/daily", headers=headers)
    assert third.status_code == 202


def test_execute_daily_run_respects_caps_and_skips_known_urls(db_session):
    from tests.helpers import make_owner

    owner = make_owner(db_session)
    known = Opportunity(
        user_id=owner.id,
        url="https://example.org/already-known",
        title="Existing Listing",
        type="internship",
        eligibility={},
        required_docs=[],
        status="new",
    )
    run = RunLog(
        user_id=owner.id,
        started_at=datetime.now(timezone.utc),
        found=0,
        added=0,
        errors=[],
    )
    db_session.add_all([known, run])
    db_session.commit()

    search_calls = []

    def fake_search(query):
        search_calls.append(query)
        idx = len(search_calls)
        return [
            {"url": "https://example.org/already-known"},
            {"url": f"https://example.org/new-{idx}-a"},
            {"url": f"https://example.org/new-{idx}-b"},
            {"url": f"https://example.org/new-{idx}-c"},
        ]

    def fake_fetch(url):
        return f"<html><body><h1>Opportunity {url}</h1><p>Deadline 2027-06-01</p></body></html>"

    def fake_extract(text, url):
        return ExtractedOpportunity(
            title=f"Title for {url}",
            type="scholarship",
            deadline="2027-06-01",
            eligibility={},
            required_docs=["CV"],
            skills_interests=["Python"],
            url=url,
        )

    finished = execute_daily_run(
        db_session,
        run.id,
        user_id=owner.id,
        search_fn=fake_search,
        fetch_fn=fake_fetch,
        extract_fn=fake_extract,
    )
    assert len(search_calls) <= MAX_SEARCHES_PER_RUN
    assert finished.added == MAX_NEW_LISTINGS_PER_RUN
    assert finished.finished_at is not None
    assert finished.errors == []


def test_sort_results_prefers_official_cern_and_smartrecruiters_over_blogs():
    from app.services.daily_runner import sort_results_preferring_official

    mixed = [
        {"url": "https://scholarshipclaude.com/blog/cern-openlab-2027"},
        {"url": "https://example.com/some-news-article"},
        {"url": "https://jobs.smartrecruiters.com/CERN/744000012345"},
        {"url": "https://openlab.cern/cern-openlab-summer-student-programme"},
    ]
    ordered = [r["url"] for r in sort_results_preferring_official(mixed)]
    assert ordered[0] == "https://jobs.smartrecruiters.com/CERN/744000012345"
    assert ordered[1] == "https://openlab.cern/cern-openlab-summer-student-programme"
    assert ordered[-1] == "https://scholarshipclaude.com/blog/cern-openlab-2027"


def test_deduplicate_opportunities_keeps_official_url_and_preserves_action_events(db_session):
    from datetime import date

    from app.models import Action
    from app.services.daily_runner import deduplicate_opportunities, normalize_programme_title
    from tests.helpers import make_owner

    owner = make_owner(db_session)
    t_blog = "CERN openlab Summer Student Programme 2027: How to Apply | ScholarshipClaude"
    t_official = "Applications open for the 2027 CERN openlab Summer Student Programme – CERN openlab"
    assert normalize_programme_title(t_blog) == normalize_programme_title(t_official)

    blog = Opportunity(
        user_id=owner.id,
        url="https://scholarshipclaude.com/blog/cern-openlab-summer-student-programme-2027-how-to-apply",
        title=t_blog,
        type="internship",
        deadline=date(2027, 1, 21),
        eligibility={},
        required_docs=["CV"],
        status="accepted",
    )
    official = Opportunity(
        user_id=owner.id,
        url="https://openlab.cern/applications-open-for-the-2027-cern-openlab-summer-student-programme",
        title=t_official,
        type="internship",
        deadline=date(2027, 1, 21),
        eligibility={},
        required_docs=["CV"],
        status="needs_review",
    )
    db_session.add_all([blog, official])
    db_session.flush()

    action = Action(
        user_id=owner.id,
        opportunity_id=blog.id,
        proposed_events=[{"summary": "Deadline", "date": "2027-01-21", "offset_days": 0}],
        note="Keep me",
        state="approved",
        calendar_event_ids=["evt-1", "evt-2", "evt-3", "evt-4"],
    )
    db_session.add(action)
    db_session.commit()

    merged = deduplicate_opportunities(db_session, user_id=owner.id)
    assert merged == 1

    remaining = db_session.query(Opportunity).all()
    assert len(remaining) == 1
    assert remaining[0].url == official.url
    assert remaining[0].status == "accepted"  # stronger status preserved

    actions = db_session.query(Action).all()
    assert len(actions) == 1
    assert actions[0].opportunity_id == official.id
    assert actions[0].calendar_event_ids == ["evt-1", "evt-2", "evt-3", "evt-4"]


