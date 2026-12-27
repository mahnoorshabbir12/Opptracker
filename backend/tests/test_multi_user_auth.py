"""Tests for owner-provisioned accounts, scrypt auth, and strict server-side isolation."""

from datetime import date, datetime, timezone
from io import BytesIO

from pypdf import PdfWriter

from app.auth import hash_password, verify_password_hash
from app.bootstrap import bootstrap_accounts
from app.config import get_settings
from app.models import Action, Document, Opportunity, Profile, RunLog, User
from app.services.daily_runner import per_user_search_limit
from tests.helpers import (
    DEMO_EMAIL,
    DEMO_PASSWORD,
    OWNER_CALENDAR_ID,
    OWNER_EMAIL,
    OWNER_PASSWORD,
    login,
    make_owner,
    make_user,
)


def _make_blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _profile_payload(**overrides) -> dict:
    payload = {
        "degree": "BS AI",
        "semester": 6,
        "cgpa": 3.7,
        "nationality": "Pakistan",
        "skills": ["Python"],
        "interests": ["AI"],
        "target_countries": ["Germany"],
        "documents_ready": ["cv"],
        "email_reminders_enabled": False,
        "reminder_email": None,
    }
    payload.update(overrides)
    return payload


def test_scrypt_password_hashing_and_verification():
    h1 = hash_password("strong-pass-123")
    h2 = hash_password("strong-pass-123")
    assert h1 != h2  # unique random salt per hash
    assert h1.startswith("scrypt$")
    assert verify_password_hash("strong-pass-123", h1) is True
    assert verify_password_hash("wrong-pass-123", h1) is False
    assert verify_password_hash("strong-pass-123", "plaintext") is False


def test_no_public_signup_and_owner_only_account_provisioning(client, db_session):
    # Public signup is completely removed.
    assert client.post(
        "/api/signup",
        json={"name": "Alice", "email": "alice@example.com", "password": "alice-password-1"},
    ).status_code == 405

    owner = make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)

    # Weak password rejected before creating anything.
    weak = client.post(
        "/api/admin/accounts",
        json={"email": "alice@example.com", "name": "Alice", "password": "short"},
    )
    assert weak.status_code == 422

    created = client.post(
        "/api/admin/accounts",
        json={
            "email": "ALICE@Example.com",
            "name": "Alice",
            "password": "alice-password-1",
            "calendar_id": OWNER_CALENDAR_ID,
        },
    )
    assert created.status_code == 201
    alice = created.json()["data"]
    assert alice["email"] == "alice@example.com"
    assert alice["role"] == "user"

    # Duplicate email and duplicate calendar ID both rejected.
    assert client.post(
        "/api/admin/accounts",
        json={"email": "alice@example.com", "password": "another-password-1"},
    ).status_code == 400
    assert client.post(
        "/api/admin/accounts",
        json={
            "email": "bob@example.com",
            "password": "bob-password-1",
            "calendar_id": OWNER_CALENDAR_ID,
        },
    ).status_code == 400

    # Logged-in non-owner cannot create accounts or assign calendars.
    client.post("/api/logout")
    login(client, "alice@example.com", "alice-password-1")
    assert client.get("/api/admin/accounts").status_code == 403
    assert client.post(
        "/api/admin/accounts",
        json={"email": "bob@example.com", "password": "bob-password-1"},
    ).status_code == 403
    assert client.put(
        f"/api/admin/accounts/{owner.id}/calendar",
        json={"calendar_id": "bob-calendar@group.calendar.google.com"},
    ).status_code == 403

    # Wrong password 401, correct password logs in.
    assert client.post(
        "/api/login", json={"email": "alice@example.com", "password": "wrong"}
    ).status_code == 401
    login(client, "alice@example.com", "alice-password-1")

    # Inactive accounts cannot log in even with the right password.
    alice_row = db_session.query(User).filter(User.email == "alice@example.com").first()
    alice_row.is_active = False
    db_session.commit()
    assert client.post(
        "/api/login", json={"email": "alice@example.com", "password": "alice-password-1"}
    ).status_code == 401


def test_password_reset_invalidates_all_existing_sessions(client, db_session, monkeypatch):
    import time

    owner = make_owner(db_session)
    base_ts = int(time.time())
    monkeypatch.setattr("app.auth.time.time", lambda: base_ts)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    old_token = client.cookies.get("opptracker_session")
    assert old_token

    # Simulate a password rotation (CLI / bootstrap) that bumps session_valid_from.
    owner.password_hash = hash_password("rotated-owner-password")
    owner.session_valid_from = datetime.fromtimestamp(base_ts + 1, tz=timezone.utc)
    db_session.commit()

    assert client.get("/api/session").status_code == 401
    assert client.get("/api/opportunities").status_code == 401
    client.cookies.clear()
    assert client.get(
        "/api/session",
        headers={"Cookie": f"opptracker_session={old_token}"},
    ).status_code == 401

    monkeypatch.setattr("app.auth.time.time", lambda: base_ts + 2)
    login(client, OWNER_EMAIL, "rotated-owner-password")
    assert client.get("/api/session").status_code == 200


def test_strict_per_user_isolation_for_profile_opportunities_and_documents(client, db_session, monkeypatch):
    import app.routes.opportunities as opp_routes
    from app.schemas import ExtractedOpportunity

    def fake_extract(text, url, llm_caller=None, limiter=None):
        return ExtractedOpportunity(
            title="Shared Fellowship 2027",
            type="scholarship",
            deadline="2027-06-01",
            eligibility={},
            required_docs=["CV"],
            skills_interests=["Python"],
            url=url,
        )

    monkeypatch.setattr(opp_routes, "extract_opportunity_from_text", fake_extract)

    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    assert client.post(
        "/api/admin/accounts",
        json={"email": "usera@example.com", "password": "password-user-a"},
    ).status_code == 201
    assert client.post(
        "/api/admin/accounts",
        json={"email": "userb@example.com", "password": "password-user-b"},
    ).status_code == 201

    # User A creates profile, opportunity, and document.
    login(client, "usera@example.com", "password-user-a")
    assert client.put("/api/profile", json=_profile_payload()).status_code == 200
    opp_a = client.post(
        "/api/opportunities",
        json={"url": "https://example.org/shared-fellowship", "text": "Shared listing"},
    )
    assert opp_a.status_code == 201
    opp_a_id = opp_a.json()["data"]["id"]

    doc_a = client.post(
        "/api/documents",
        files={"file": ("cv_a.pdf", _make_blank_pdf(), "application/pdf")},
        data={"doc_type": "cv"},
    )
    assert doc_a.status_code == 201
    doc_a_id = doc_a.json()["data"]["id"]
    a_download = client.get(f"/api/documents/{doc_a_id}/download")
    assert a_download.status_code == 200
    assert a_download.content == _make_blank_pdf()

    # Switch to User B.
    client.post("/api/logout")
    login(client, "userb@example.com", "password-user-b")

    # User B has an isolated empty profile, zero opportunities, zero documents.
    prof_b = client.get("/api/profile").json()["data"]
    assert prof_b["degree"] == ""
    assert prof_b["nationality"] == ""
    assert client.get("/api/opportunities").json()["data"]["items"] == []
    assert client.get("/api/documents").json()["data"]["items"] == []

    # Cross-user probes return 404 (never leak existence).
    assert client.patch(f"/api/opportunities/{opp_a_id}", json={"status": "skipped"}).status_code == 404
    assert client.get(f"/api/documents/{doc_a_id}/download").status_code == 404
    assert client.put(
        f"/api/documents/{doc_a_id}",
        files={"file": ("evil.pdf", _make_blank_pdf(), "application/pdf")},
    ).status_code == 404
    assert client.delete(f"/api/documents/{doc_a_id}").status_code == 404

    # User B CAN save the exact same URL independently.
    opp_b = client.post(
        "/api/opportunities",
        json={"url": "https://example.org/shared-fellowship", "text": "Shared listing"},
    )
    assert opp_b.status_code == 201
    assert opp_b.json()["data"]["id"] != opp_a_id
    assert client.get("/api/opportunities").json()["data"]["items"][0]["id"] == opp_b.json()["data"]["id"]
    assert db_session.query(Opportunity).filter(Opportunity.user_id.is_not(None)).count() == 2


def test_cross_user_actions_and_langgraph_threads_are_isolated(client, db_session):
    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    for email, password, calendar in (
        ("usera@example.com", "password-user-a", "cal-a@group.calendar.google.com"),
        ("userb@example.com", "password-user-b", "cal-b@group.calendar.google.com"),
    ):
        assert client.post(
            "/api/admin/accounts",
            json={"email": email, "password": password, "calendar_id": calendar},
        ).status_code == 201

    login(client, "usera@example.com", "password-user-a")
    opp = Opportunity(
        user_id=db_session.query(User).filter(User.email == "usera@example.com").first().id,
        url="https://example.org/user-a-deadline",
        title="User A Fellowship",
        type="scholarship",
        deadline=date(2027, 8, 15),
        eligibility={},
        required_docs=["CV"],
        status="new",
    )
    db_session.add(opp)
    db_session.commit()
    assert client.patch(f"/api/opportunities/{opp.id}", json={"status": "accepted"}).status_code == 200

    action = db_session.query(Action).filter(Action.opportunity_id == opp.id).first()
    assert action is not None
    assert action.user_id == opp.user_id
    assert action.thread_id.startswith(f"user-{opp.user_id}:opp-")

    # User B cannot list or decide User A's action or resume its thread.
    client.post("/api/logout")
    login(client, "userb@example.com", "password-user-b")
    assert client.get("/api/actions").json()["data"]["items"] == []
    assert client.post(f"/api/actions/{action.id}/decision", json={"decision": "reject"}).status_code == 404

    userb_id = db_session.query(User).filter(User.email == "userb@example.com").first().id
    assert not action.thread_id.startswith(f"user-{userb_id}:")


def test_calendar_assignment_is_owner_only_and_approval_requires_calendar(client, db_session, monkeypatch):
    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    created = client.post(
        "/api/admin/accounts",
        json={"email": "scout@example.com", "password": "scout-password-1"},
    )
    assert created.status_code == 201
    scout_id = created.json()["data"]["id"]

    login(client, "scout@example.com", "scout-password-1")
    # Non-owner cannot assign their own calendar through profile updates.
    denied = client.put(
        "/api/profile",
        json=_profile_payload(calendar_id="scout-calendar@group.calendar.google.com"),
    )
    assert denied.status_code == 403
    assert client.get("/api/profile").json()["data"]["calendar_id"] is None

    opp = Opportunity(
        user_id=scout_id,
        url="https://example.org/scout-no-calendar",
        title="Scout Fellowship",
        type="scholarship",
        deadline=date(2027, 9, 1),
        eligibility={},
        required_docs=[],
        status="new",
    )
    db_session.add(opp)
    db_session.commit()
    assert client.patch(f"/api/opportunities/{opp.id}", json={"status": "accepted"}).status_code == 200
    action = db_session.query(Action).filter(Action.opportunity_id == opp.id).first()
    blocked = client.post(f"/api/actions/{action.id}/decision", json={"decision": "approve"})
    assert blocked.status_code == 400
    assert "No calendar ID" in blocked.json()["detail"]

    # Owner assigns a unique calendar ID; duplicate assignments are rejected.
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    assert client.put("/api/profile", json=_profile_payload(calendar_id=OWNER_CALENDAR_ID)).status_code == 200
    assert client.put(
        f"/api/admin/accounts/{scout_id}/calendar",
        json={"calendar_id": OWNER_CALENDAR_ID},
    ).status_code == 400
    assigned = client.put(
        f"/api/admin/accounts/{scout_id}/calendar",
        json={"calendar_id": "scout-calendar@group.calendar.google.com"},
    )
    assert assigned.status_code == 200
    assert assigned.json()["data"]["calendar_id"] == "scout-calendar@group.calendar.google.com"


def test_reminders_are_blocked_for_non_owners_and_demo(client, db_session, monkeypatch):
    monkeypatch.setenv("RESEND_DOMAIN_VERIFIED", "false")
    get_settings.cache_clear()

    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    assert client.post(
        "/api/admin/accounts",
        json={"email": "user@example.com", "password": "user-password-1"},
    ).status_code == 201
    client.post("/api/logout")

    login(client, "user@example.com", "user-password-1")
    prof = client.get("/api/profile").json()["data"]
    assert prof["can_enable_reminders"] is False
    assert "Verify your email address" in prof["reminders_disabled_reason"]

    # Mark the user's email verified, but without a verified Resend domain reminders stay blocked.
    user_row = db_session.query(User).filter(User.email == "user@example.com").first()
    user_profile = db_session.query(Profile).filter(Profile.user_id == user_row.id).first()
    user_profile.email_verified = True
    db_session.commit()
    prof = client.get("/api/profile").json()["data"]
    assert prof["can_enable_reminders"] is False
    assert "verified Resend sending domain" in prof["reminders_disabled_reason"]
    updated = client.put(
        "/api/profile",
        json=_profile_payload(
            email_reminders_enabled=True,
            reminder_email="user@example.com",
        ),
    ).json()["data"]
    assert updated["email_reminders_enabled"] is False
    assert updated["reminder_email"] is None

    # Demo account cannot enable reminders either.
    demo = make_user(db_session, email=DEMO_EMAIL, password=DEMO_PASSWORD, role="demo")
    db_session.add(Profile(user_id=demo.id, email_verified=True, email_reminders_enabled=True, reminder_email="demo@example.com"))
    db_session.commit()
    client.post("/api/logout")
    login(client, DEMO_EMAIL, DEMO_PASSWORD)
    demo_prof = client.get("/api/profile").json()["data"]
    assert demo_prof["can_enable_reminders"] is False
    assert demo_prof["email_reminders_enabled"] is False
    get_settings.cache_clear()


def test_demo_bootstrap_is_clean_and_excludes_email_and_private_data(client, db_session):
    owner = make_owner(db_session)
    demo = make_user(db_session, email=DEMO_EMAIL, password="legacy-demo-password", role="demo")
    old_hash = demo.password_hash

    # Owner data: two public listings, one email:// listing, one document, one action.
    public_a = Opportunity(
        user_id=owner.id, url="https://example.org/public-a", title="Public A",
        type="scholarship", eligibility={}, required_docs=[], status="new",
    )
    public_b = Opportunity(
        user_id=owner.id, url="https://example.org/public-b", title="Public B",
        type="internship", eligibility={}, required_docs=[], status="accepted",
    )
    email_opp = Opportunity(
        user_id=owner.id, url="email://forwarded-1", title="Forwarded Email",
        type="other", eligibility={}, required_docs=[], status="new",
    )
    db_session.add_all([public_a, public_b, email_opp])
    db_session.add(Document(
        user_id=owner.id, doc_type="cv", filename="owner-cv.pdf",
        content_type="application/pdf", size_bytes=10, content=b"pdf",
    ))
    db_session.flush()
    db_session.add(Action(
        user_id=owner.id, opportunity_id=public_b.id, state="approved",
        proposed_events=[], calendar_event_ids=["owner-evt-1"],
    ))
    db_session.flush()

    # Dirty demo state that bootstrap must wipe.
    demo_profile = Profile(
        user_id=demo.id,
        degree="BS Private",
        calendar_id="demo-private@group.calendar.google.com",
        email_verified=True,
        reminder_email="private@example.com",
    )
    db_session.add(Document(
        user_id=demo.id, doc_type="cv", filename="demo-cv.pdf",
        content_type="application/pdf", size_bytes=10, content=b"pdf",
    ))
    db_session.add(Opportunity(
        user_id=demo.id, url="email://demo-private", title="Private Email",
        type="other", eligibility={}, required_docs=[], status="accepted",
    ))
    db_session.commit()

    bootstrap_accounts(db_session, sync_demo=True)

    db_session.refresh(demo)
    assert demo.password_hash != old_hash
    assert verify_password_hash(DEMO_PASSWORD, demo.password_hash) is True
    assert verify_password_hash("legacy-demo-password", demo.password_hash) is False

    demo_profile = db_session.query(Profile).filter(Profile.user_id == demo.id).first()
    assert demo_profile.degree == ""
    assert demo_profile.calendar_id is None
    assert demo_profile.email_verified is False
    assert demo_profile.reminder_email is None

    assert db_session.query(Document).filter(Document.user_id == demo.id).count() == 0
    assert db_session.query(Action).filter(Action.user_id == demo.id).count() == 0
    urls = {o.url for o in db_session.query(Opportunity).filter(Opportunity.user_id == demo.id).all()}
    assert urls == {"https://example.org/public-a", "https://example.org/public-b"}

    # Demo login works with DEMO_PASSWORD and sees only the public listings.
    client.post("/api/logout")
    login(client, DEMO_EMAIL, DEMO_PASSWORD)
    items = client.get("/api/opportunities").json()["data"]["items"]
    assert {item["url"] for item in items} == urls
    assert all(item["status"] != "accepted" for item in items)
    assert client.get("/api/documents").json()["data"]["items"] == []


def test_bootstrap_keeps_owner_provisioned_accounts_active(db_session):
    owner = make_owner(db_session)
    user = make_user(db_session, email="active-user@example.com", password="active-user-pass")

    bootstrap_accounts(db_session, sync_demo=False)

    db_session.refresh(owner)
    db_session.refresh(user)
    assert owner.is_active is True
    assert user.is_active is True


def test_run_history_and_search_status_are_per_user(client, db_session, monkeypatch):
    import app.routes.search_now as sn_routes

    monkeypatch.setattr(sn_routes, "_run_manual_in_background", lambda run_id, user_id: None)
    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    assert client.post(
        "/api/admin/accounts",
        json={"email": "usera@example.com", "password": "password-user-a"},
    ).status_code == 201

    owner_id = db_session.query(User).filter(User.email == OWNER_EMAIL).first().id
    usera_id = db_session.query(User).filter(User.email == "usera@example.com").first().id
    now = datetime.now(timezone.utc)
    db_session.add(RunLog(
        user_id=owner_id, trigger="manual", status="completed", searches_used=3,
        started_at=now, finished_at=now, found=5, added=2, errors=["owner-error"],
    ))
    db_session.add(RunLog(
        user_id=usera_id, trigger="manual", status="completed", searches_used=1,
        started_at=now, finished_at=now, found=1, added=1, errors=["usera-error"],
    ))
    db_session.commit()

    client.post("/api/logout")
    login(client, "usera@example.com", "password-user-a")
    st = client.get("/api/search-now/status").json()["data"]
    assert st["daily_searches_used"] == 1
    assert st["global_daily_searches_used"] == 4
    assert st["run"]["errors"] == ["usera-error"]
    assert st["run"]["id"] != db_session.query(RunLog).filter(RunLog.user_id == owner_id).first().id


def test_demo_has_smaller_search_limit_and_no_scheduled_daily_runs(client, db_session, monkeypatch):
    import app.routes.internal as internal_routes

    monkeypatch.setattr(internal_routes, "_run_daily_in_background", lambda run_id, user_id: None)
    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    assert client.post(
        "/api/admin/accounts",
        json={"email": "usera@example.com", "password": "password-user-a"},
    ).status_code == 201
    demo = make_user(db_session, email=DEMO_EMAIL, password=DEMO_PASSWORD, role="demo")

    settings = get_settings()
    assert per_user_search_limit(db_session, demo.id) == settings.demo_daily_search_limit
    assert settings.demo_daily_search_limit < settings.per_user_daily_search_limit

    res = client.post(
        "/internal/daily",
        headers={"X-Cron-Secret": settings.cron_secret},
    )
    assert res.status_code == 202
    accounts = res.json()["data"]["accounts"]
    user_ids = {a["user_id"] for a in accounts}
    assert len(accounts) == 2
    assert demo.id not in user_ids
