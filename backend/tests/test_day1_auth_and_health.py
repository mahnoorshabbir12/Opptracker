import pytest
from sqlalchemy.exc import IntegrityError

from app.auth import SESSION_COOKIE_NAME
from app.models import Action, Opportunity, Profile, RunLog


def test_health_endpoint_ok(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"data": {"status": "ok", "database": "ok"}}


def test_session_requires_auth(client):
    res = client.get("/api/session")
    assert res.status_code == 401


def test_auth_status_unauthenticated(client):
    res = client.get("/api/auth-status")
    assert res.status_code == 200
    assert res.json() == {"data": {"authenticated": False}}


def test_login_logout_flow(client):
    bad = client.post("/api/login", json={"password": "wrong-password"})
    assert bad.status_code == 401

    ok = client.post("/api/login", json={"password": "test-secret-pass"})
    assert ok.status_code == 200
    assert ok.json() == {"data": {"authenticated": True}}
    assert SESSION_COOKIE_NAME in ok.cookies
    set_cookie_header = ok.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie_header

    session_res = client.get("/api/session")
    assert session_res.status_code == 200
    assert session_res.json() == {"data": {"authenticated": True}}

    status_res = client.get("/api/auth-status")
    assert status_res.json() == {"data": {"authenticated": True}}

    logout_res = client.post("/api/logout")
    assert logout_res.status_code == 200
    assert logout_res.json() == {"data": {"authenticated": False}}

    after = client.get("/api/session")
    assert after.status_code == 401


def test_tampered_session_cookie_rejected(client):
    client.cookies.set(SESSION_COOKIE_NAME, "not-a-valid-signed-token")
    res = client.get("/api/session")
    assert res.status_code == 401


def test_login_rate_limiting(client):
    for _ in range(5):
        res = client.post("/api/login", json={"password": "wrong"})
        assert res.status_code == 401

    blocked = client.post("/api/login", json={"password": "test-secret-pass"})
    assert blocked.status_code == 429
    assert "retry-after" in {k.lower() for k in blocked.headers.keys()}


def test_opportunity_unique_url_and_status_constraint(db_session):
    opp1 = Opportunity(
        url="https://example.org/fellowship",
        title="Example Fellowship",
        type="scholarship",
        eligibility={},
        required_docs=["cv"],
        status="new",
    )
    db_session.add(opp1)
    db_session.commit()

    duplicate = Opportunity(
        url="https://example.org/fellowship",
        title="Duplicate Fellowship",
        type="scholarship",
        eligibility={},
        required_docs=[],
        status="new",
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    bad_status = Opportunity(
        url="https://example.org/bad-status",
        title="Bad Status",
        type="internship",
        eligibility={},
        required_docs=[],
        status="invalid_state",
    )
    db_session.add(bad_status)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_profile_action_and_run_log_roundtrip(db_session):
    profile = Profile(
        degree="BS Computer Science",
        semester=5,
        cgpa=3.6,
        nationality="Pakistan",
        skills=["python", "react"],
        interests=["ai"],
        target_countries=["Germany", "UK"],
        documents_ready=["cv", "transcript"],
    )
    opp = Opportunity(
        url="https://example.org/intern",
        title="Summer Research Intern",
        type="research",
        eligibility={"min_cgpa": 3.2},
        required_docs=["cv", "transcript"],
        status="needs_review",
    )
    db_session.add_all([profile, opp])
    db_session.flush()

    action = Action(
        opportunity_id=opp.id,
        proposed_events=[],
        note="Prepare SOP",
        state="pending",
        calendar_event_ids=[],
    )
    log = RunLog(found=5, added=2, errors=[])
    db_session.add_all([action, log])
    db_session.commit()

    assert db_session.query(Profile).count() == 1
    assert db_session.query(Opportunity).count() == 1
    assert db_session.query(Action).count() == 1
    assert db_session.query(RunLog).count() == 1
