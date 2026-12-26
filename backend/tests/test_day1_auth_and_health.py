import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.auth import SESSION_COOKIE_NAME
from app.config import Settings, get_settings
from app.main import create_app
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
    from app.models import User

    owner = User(email="owner@example.com", name="Owner", password_hash="scrypt$test")
    db_session.add(owner)
    db_session.flush()

    opp1 = Opportunity(
        user_id=owner.id,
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
        user_id=owner.id,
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
        user_id=owner.id,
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


def test_render_uses_cf_connecting_ip_for_rate_limit(client, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    get_settings.cache_clear()

    # Rotating X-Forwarded-For must NOT bypass rate limiting when CF-Connecting-IP is constant.
    for attempt in range(5):
        res = client.post(
            "/api/login",
            json={"password": "wrong"},
            headers={
                "CF-Connecting-IP": "203.0.113.10",
                "X-Forwarded-For": f"10.0.0.{attempt}, 198.51.100.{attempt}",
            },
        )
        assert res.status_code == 401

    blocked = client.post(
        "/api/login",
        json={"password": "test-secret-pass"},
        headers={
            "CF-Connecting-IP": "203.0.113.10",
            "X-Forwarded-For": "10.0.0.99, 198.51.100.99",
        },
    )
    assert blocked.status_code == 429

    # A different CF-Connecting-IP is tracked independently.
    other_ip = client.post(
        "/api/login",
        json={"password": "test-secret-pass"},
        headers={"CF-Connecting-IP": "198.51.100.7"},
    )
    assert other_ip.status_code == 200
    get_settings.cache_clear()


def test_non_render_ignores_forwarded_headers_and_uses_direct_client(client, monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    get_settings.cache_clear()

    # Rotating CF-Connecting-IP and X-Forwarded-For must NOT bypass rate limiting outside Render.
    for attempt in range(5):
        res = client.post(
            "/api/login",
            json={"password": "wrong"},
            headers={
                "CF-Connecting-IP": f"203.0.113.{attempt}",
                "X-Forwarded-For": f"10.0.0.{attempt}, 198.51.100.{attempt}",
            },
        )
        assert res.status_code == 401

    blocked = client.post(
        "/api/login",
        json={"password": "test-secret-pass"},
        headers={
            "CF-Connecting-IP": "203.0.113.200",
            "X-Forwarded-For": "198.51.100.200",
        },
    )
    assert blocked.status_code == 429


def test_failed_login_logs_ip_headers(client, caplog, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    get_settings.cache_clear()

    with caplog.at_level("WARNING", logger="app.routes.auth"):
        res = client.post(
            "/api/login",
            json={"password": "wrong"},
            headers={
                "CF-Connecting-IP": "203.0.113.42",
                "X-Forwarded-For": "1.2.3.4, 203.0.113.42",
            },
        )
    assert res.status_code == 401
    assert "cf_connecting_ip='203.0.113.42'" in caplog.text
    assert "x_forwarded_for='1.2.3.4, 203.0.113.42'" in caplog.text
    get_settings.cache_clear()


def test_render_startup_cannot_skip_secret_validation_when_env_unset(monkeypatch):
    # Even if ENVIRONMENT is completely unset, RENDER=true must trigger validation.
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.delenv("CRON_SECRET", raising=False)
    get_settings.cache_clear()

    with pytest.raises(RuntimeError, match="APP_PASSWORD, SESSION_SECRET, CRON_SECRET"):
        with TestClient(create_app()):
            pass

    get_settings.cache_clear()


def test_production_startup_rejects_default_and_empty_secrets(monkeypatch):
    # Default placeholders in production must abort startup
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("APP_PASSWORD", "change-me-in-env")
    monkeypatch.setenv("SESSION_SECRET", "change-me-to-a-long-random-secret")
    monkeypatch.setenv("CRON_SECRET", "change-me-to-another-long-random-secret")
    get_settings.cache_clear()

    with pytest.raises(RuntimeError, match="APP_PASSWORD, SESSION_SECRET, CRON_SECRET"):
        with TestClient(create_app()):
            pass

    # Empty strings in production must also abort startup
    monkeypatch.setenv("APP_PASSWORD", "")
    monkeypatch.setenv("SESSION_SECRET", "   ")
    monkeypatch.setenv("CRON_SECRET", "real-cron-value-987654321")
    get_settings.cache_clear()

    with pytest.raises(RuntimeError, match="APP_PASSWORD, SESSION_SECRET"):
        with TestClient(create_app()):
            pass

    # Real non-placeholder secrets allow production startup
    monkeypatch.setenv("APP_PASSWORD", "s3cure-student-pass-42")
    monkeypatch.setenv("SESSION_SECRET", "f8a7c9e2b4d60123456789abcdef0123")
    monkeypatch.setenv("CRON_SECRET", "9d8c7b6a5e4f3210fedcba9876543210")
    get_settings.cache_clear()

    with TestClient(create_app()):
        pass

    get_settings.cache_clear()


def test_development_startup_allows_default_secrets():
    cfg = Settings(environment="development")
    cfg.validate_for_startup()  # should not raise

