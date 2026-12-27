"""Tests for v2 Feature 1: Search now button, cooldown, per-user + global quotas, interrupted runs."""

from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_settings
from app.models import RunLog
from app.services.daily_runner import (
    find_active_run,
    get_daily_searches_used,
    get_manual_cooldown_seconds,
)
from app.services.extractor import DailyBudgetExhaustedError, consume_daily_groq_tokens
from tests.helpers import OWNER_EMAIL, OWNER_PASSWORD, login, make_owner


def _login(client, db_session):
    owner = make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    return owner


def test_search_now_requires_auth(client):
    assert client.post("/api/search-now").status_code == 401
    assert client.get("/api/search-now/status").status_code == 401


def test_search_now_lock_and_cooldown(client, db_session, monkeypatch):
    import app.routes.search_now as sn_routes

    monkeypatch.setattr(sn_routes, "_run_manual_in_background", lambda run_id, user_id: None)
    owner = _login(client, db_session)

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
    assert get_manual_cooldown_seconds(db_session, user_id=owner.id) == 0

    second = client.post("/api/search-now")
    assert second.status_code == 202


def test_global_daily_tavily_quota_blocks_when_limit_used(client, db_session, monkeypatch):
    import app.routes.search_now as sn_routes

    monkeypatch.setattr(sn_routes, "_run_manual_in_background", lambda run_id, user_id: None)
    owner = _login(client, db_session)
    global_limit = get_settings().global_daily_search_limit

    now = datetime.now(timezone.utc)
    for hours_ago in (3, 2):
        db_session.add(
            RunLog(
                user_id=owner.id,
                trigger="scheduled",
                status="completed",
                searches_used=global_limit // 2,
                started_at=now - timedelta(hours=hours_ago),
                finished_at=now - timedelta(hours=hours_ago - 0.1),
                found=4,
                added=2,
                errors=[],
            )
        )
    db_session.commit()

    assert get_daily_searches_used(db_session) == global_limit
    blocked = client.post("/api/search-now")
    assert blocked.status_code == 429
    assert "Daily search quota" in blocked.json()["detail"]


def test_per_user_search_quota_is_isolated(client, db_session, monkeypatch):
    import app.routes.search_now as sn_routes
    from tests.helpers import make_user

    monkeypatch.setattr(sn_routes, "_run_manual_in_background", lambda run_id, user_id: None)
    owner = _login(client, db_session)
    other = make_user(db_session, email="other@example.com", password="other-password-1")

    now = datetime.now(timezone.utc)
    db_session.add(
        RunLog(
            user_id=owner.id,
            trigger="manual",
            status="completed",
            searches_used=get_settings().per_user_daily_search_limit,
            started_at=now - timedelta(hours=2),
            finished_at=now - timedelta(hours=1),
            found=0,
            added=0,
            errors=[],
        )
    )
    db_session.commit()

    assert client.post("/api/search-now").status_code == 429
    # Other user has separate quota and separate cooldown.
    login(client, other.email, "other-password-1")
    assert client.post("/api/search-now").status_code == 202


def test_stale_run_marked_interrupted_on_next_check(db_session):
    from tests.helpers import make_owner

    owner = make_owner(db_session)
    stale = RunLog(
        user_id=owner.id,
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
    from tests.helpers import make_owner

    owner = make_owner(db_session)
    total = consume_daily_groq_tokens(db_session, 1500, daily_limit=2000, user_id=owner.id)
    assert total == 1500
    with pytest.raises(DailyBudgetExhaustedError):
        consume_daily_groq_tokens(db_session, 600, daily_limit=2000, user_id=owner.id)


def test_groq_daily_token_budget_is_per_user_and_global(db_session, monkeypatch):
    from tests.helpers import make_owner, make_user

    monkeypatch.setenv("GLOBAL_DAILY_GROQ_TOKENS", "10000")
    get_settings.cache_clear()
    owner = make_owner(db_session)
    other = make_user(db_session, email="other@example.com", password="other-password-1")
    settings = get_settings()

    # Owner uses up the global daily Groq cap; another user is then blocked too.
    consume_daily_groq_tokens(
        db_session,
        settings.global_daily_groq_tokens - 100,
        user_id=owner.id,
    )
    with pytest.raises(DailyBudgetExhaustedError, match="global"):
        consume_daily_groq_tokens(db_session, 200, user_id=other.id)
    get_settings.cache_clear()


def test_groq_per_user_cap_does_not_block_other_users(db_session):
    from tests.helpers import make_owner, make_user

    owner = make_owner(db_session)
    other = make_user(db_session, email="other@example.com", password="other-password-1")
    limit = get_settings().per_user_daily_groq_tokens

    consume_daily_groq_tokens(db_session, limit, user_id=owner.id)
    with pytest.raises(DailyBudgetExhaustedError, match="per-user"):
        consume_daily_groq_tokens(db_session, 100, user_id=owner.id)
    # The other user's own bucket is untouched; the returned number is the global total.
    assert consume_daily_groq_tokens(db_session, 100, user_id=other.id) >= limit + 100


def test_search_now_scopes_results_to_user_and_reports_live_progress(client, db_session, monkeypatch):
    from app.models import Opportunity
    from app.schemas import ExtractedOpportunity
    from app.services.daily_runner import execute_daily_run

    _login(client, db_session)
    created = client.post(
        "/api/admin/accounts",
        json={"email": "scout@example.com", "name": "Scout", "password": "scout-password-1"},
    )
    assert created.status_code == 201
    user_id = created.json()["data"]["id"]
    login(client, "scout@example.com", "scout-password-1")

    run = RunLog(
        user_id=user_id,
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
