"""Tests for v2 Feature 1: Search now button, cooldown, shared quotas, interrupted runs."""

from datetime import datetime, timedelta, timezone

import pytest

from app.models import RunLog
from app.services.daily_runner import (
    MAX_SEARCHES_PER_DAY,
    find_active_run,
    get_daily_searches_used,
    get_manual_cooldown_seconds,
)
from app.services.extractor import DailyBudgetExhaustedError, consume_daily_groq_tokens


def _login(client) -> None:
    assert client.post("/api/login", json={"password": "test-secret-pass"}).status_code == 200


def test_search_now_requires_auth(client):
    assert client.post("/api/search-now").status_code == 401
    assert client.get("/api/search-now/status").status_code == 401


def test_search_now_lock_and_cooldown(client, db_session, monkeypatch):
    import app.routes.search_now as sn_routes

    monkeypatch.setattr(sn_routes, "_run_manual_in_background", lambda run_id, user_id=None: None)
    _login(client)

    first = client.post("/api/search-now")
    assert first.status_code == 202
    assert first.json()["data"]["trigger"] == "manual"

    # Active run lock → 409
    assert client.post("/api/search-now").status_code == 409

    # Finish the run right now; 1-hour cooldown must still return 429
    run = db_session.query(RunLog).first()
    run.finished_at = datetime.now(timezone.utc)
    run.status = "completed"
    db_session.commit()

    blocked = client.post("/api/search-now")
    assert blocked.status_code == 429
    assert "retry-after" in {k.lower() for k in blocked.headers.keys()}

    # Move started_at past 60 min → allowed again
    run.started_at = datetime.now(timezone.utc) - timedelta(minutes=61)
    db_session.commit()
    assert get_manual_cooldown_seconds(db_session) == 0

    second = client.post("/api/search-now")
    assert second.status_code == 202


def test_shared_daily_tavily_quota_blocks_when_16_used(client, db_session, monkeypatch):
    import app.routes.search_now as sn_routes

    monkeypatch.setattr(sn_routes, "_run_manual_in_background", lambda run_id, user_id=None: None)
    _login(client)

    now = datetime.now(timezone.utc)
    db_session.add(
        RunLog(
            trigger="scheduled",
            status="completed",
            searches_used=8,
            started_at=now - timedelta(hours=3),
            finished_at=now - timedelta(hours=2, minutes=50),
            found=4,
            added=2,
            errors=[],
        )
    )
    db_session.add(
        RunLog(
            trigger="scheduled",
            status="completed",
            searches_used=8,
            started_at=now - timedelta(hours=2),
            finished_at=now - timedelta(hours=1, minutes=50),
            found=4,
            added=2,
            errors=[],
        )
    )
    db_session.commit()

    assert get_daily_searches_used(db_session) == MAX_SEARCHES_PER_DAY
    blocked = client.post("/api/search-now")
    assert blocked.status_code == 429
    assert "Daily search quota" in blocked.json()["detail"]


def test_stale_run_marked_interrupted_on_next_check(db_session):
    stale = RunLog(
        trigger="manual",
        status="running",
        searches_used=3,
        started_at=datetime.now(timezone.utc) - timedelta(minutes=35),
        finished_at=None,
        found=2,
        added=1,
        errors=[],
    )
    db_session.add(stale)
    db_session.commit()

    assert find_active_run(db_session) is None
    db_session.refresh(stale)
    assert stale.status == "interrupted"
    assert stale.finished_at is not None


def test_persistent_groq_daily_token_usage(db_session):
    total = consume_daily_groq_tokens(db_session, 1500, daily_limit=2000)
    assert total == 1500
    with pytest.raises(DailyBudgetExhaustedError):
        consume_daily_groq_tokens(db_session, 600, daily_limit=2000)


def test_search_now_scopes_results_to_user_and_reports_live_progress(client, db_session, monkeypatch):
    from app.models import Opportunity, User
    from app.schemas import ExtractedOpportunity
    from app.services.daily_runner import execute_daily_run

    signup = client.post(
        "/api/signup",
        json={"name": "Scout", "email": "scout@example.com", "password": "scout-password-1"},
    )
    assert signup.status_code == 201
    user_id = signup.json()["data"]["user"]["id"]

    run = RunLog(
        trigger="manual",
        status="running",
        searches_used=0,
        started_at=datetime.now(timezone.utc),
        finished_at=None,
        found=0,
        added=0,
        errors=[],
    )
    db_session.add(run)
    db_session.commit()

    execute_daily_run(
        db_session,
        run.id,
        user_id=user_id,
        search_fn=lambda _q: [{"url": "https://openlab.cern/test-scout-2027"}],
        fetch_fn=lambda _u: "<html><body><h1>CERN Scout Programme 2027</h1></body></html>",
        extract_fn=lambda text, url: ExtractedOpportunity(
            title="CERN Scout Programme 2027",
            type="internship",
            deadline="2027-06-01",
            eligibility={},
            required_docs=["CV"],
            skills_interests=["Python"],
            url=url,
        ),
    )

    opps = db_session.query(Opportunity).filter(Opportunity.user_id == user_id).all()
    assert len(opps) == 1
    assert opps[0].user_id == user_id

    st = client.get("/api/search-now/status").json()["data"]
    assert st["daily_searches_used"] >= 1
    assert st["run"]["searches_used"] >= 1
    assert st["run"]["added"] == 1

