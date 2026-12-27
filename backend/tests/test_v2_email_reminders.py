"""Tests for v2 Feature 2: Resend HTTP API email reminders, idempotency, late runs, retries."""

from datetime import date, timedelta

import httpx
import pytest

from app.config import get_settings
from app.models import Action, EmailLog, Opportunity, Profile
from app.services.email_service import (
    latest_due_reminder_offset,
    send_due_email_reminders,
    send_email_via_resend,
)
from tests.helpers import make_owner, make_user


def _setup_profile_and_opp(
    db,
    *,
    user=None,
    enabled=True,
    email="me@example.com",
    status="accepted",
    action_state="approved",
    days_left=3,
):
    from tests.helpers import make_owner

    owner = user or make_owner(db)
    prof = Profile(
        user_id=owner.id,
        degree="BS CS",
        semester=5,
        nationality="Pakistan",
        skills=[],
        interests=[],
        target_countries=[],
        documents_ready=[],
        email_verified=True,
        email_reminders_enabled=enabled,
        reminder_email=email,
    )
    deadline = date(2026, 12, 25) + timedelta(days=days_left)
    opp = Opportunity(
        user_id=owner.id,
        url=f"https://openlab.cern/test-{owner.id[:8]}-{days_left}-{status}",
        title="CERN Summer Test",
        type="internship",
        deadline=deadline,
        eligibility={},
        required_docs=[],
        status=status,
    )
    db.add_all([prof, opp])
    db.flush()
    action = Action(
        user_id=owner.id,
        opportunity_id=opp.id,
        proposed_events=[],
        note="Submit CV",
        state=action_state,
        calendar_event_ids=[],
    )
    db.add(action)
    db.commit()
    return prof, opp, action


def test_latest_due_reminder_offset_handles_missed_runs():
    assert latest_due_reminder_offset(8) is None
    assert latest_due_reminder_offset(7) == 7
    assert latest_due_reminder_offset(5) == 7  # missed day 7 → send 7 once
    assert latest_due_reminder_offset(3) == 3
    assert latest_due_reminder_offset(2) == 3  # missed day 3 → send 3, not both 7 & 3
    assert latest_due_reminder_offset(1) == 1
    assert latest_due_reminder_offset(0) == 1  # missed day 1 → send 1
    assert latest_due_reminder_offset(-1) is None


def test_reminders_respect_opt_out_status_and_deduplicate(db_session, monkeypatch):
    monkeypatch.setenv("ALERT_EMAIL", "me@example.com")
    get_settings.cache_clear()

    sent_calls = []

    def fake_send(**kwargs):
        sent_calls.append(kwargs)
        return "re_msg_123"

    # Opted out → sends nothing
    _setup_profile_and_opp(db_session, enabled=False, days_left=3)
    res_off = send_due_email_reminders(db_session, today=date(2026, 12, 25), sender_fn=fake_send)
    assert res_off["sent"] == 0
    assert sent_calls == []

    # Turn on reminders
    prof = db_session.query(Profile).first()
    prof.email_reminders_enabled = True
    db_session.commit()

    # First run sends offset 3 once
    res1 = send_due_email_reminders(db_session, today=date(2026, 12, 25), sender_fn=fake_send)
    assert res1["sent"] == 1
    assert len(sent_calls) == 1
    assert sent_calls[0]["recipient"] == "me@example.com"

    # Second run MUST NOT send duplicate
    res2 = send_due_email_reminders(db_session, today=date(2026, 12, 25), sender_fn=fake_send)
    assert res2["sent"] == 0
    assert len(sent_calls) == 1

    log = db_session.query(EmailLog).first()
    assert log.status == "sent"
    assert log.provider_message_id == "re_msg_123"
    get_settings.cache_clear()


def test_non_owner_reminders_disabled_until_custom_domain_verified(db_session, monkeypatch):
    monkeypatch.setenv("ALERT_EMAIL", "me@example.com")
    monkeypatch.setenv("RESEND_DOMAIN_VERIFIED", "false")
    get_settings.cache_clear()

    other = make_user(db_session, email="other@example.com", password="other-password")
    _setup_profile_and_opp(db_session, user=other, enabled=True, email="other@example.com", days_left=3)

    sent = []
    res = send_due_email_reminders(
        db_session,
        today=date(2026, 12, 25),
        sender_fn=lambda **kw: sent.append(kw) or "re_disabled",
    )
    assert res["sent"] == 0
    assert sent == []
    assert db_session.query(EmailLog).count() == 0

    monkeypatch.setenv("RESEND_FROM", "reminders@opptracker.example")
    monkeypatch.setenv("RESEND_DOMAIN_VERIFIED", "true")
    get_settings.cache_clear()
    res2 = send_due_email_reminders(
        db_session,
        today=date(2026, 12, 25),
        sender_fn=lambda **kw: sent.append(kw) or "re_ok",
    )
    assert res2["sent"] == 1
    assert sent[0]["recipient"] == "other@example.com"
    assert sent[0]["user_id"] == other.id
    get_settings.cache_clear()


def test_recipient_other_than_alert_email_is_blocked(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
    monkeypatch.setenv("ALERT_EMAIL", "me@example.com")
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="ALERT_EMAIL"):
        send_email_via_resend(
            recipient="someone-else@example.com",
            subject="Hi",
            html="<p>Test</p>",
            idempotency_key="opptracker/1/3/2027-01-01",
        )
    get_settings.cache_clear()


def test_resend_retries_transient_500_and_sends_idempotency_key(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
    monkeypatch.setenv("ALERT_EMAIL", "me@example.com")
    get_settings.cache_clear()

    attempts = []

    def fake_post(url, headers, json, timeout):
        attempts.append((url, headers))
        if len(attempts) == 1:
            return httpx.Response(500, text="temporary outage")
        return httpx.Response(200, json={"id": "re_ok_456"})

    msg_id = send_email_via_resend(
        recipient="me@example.com",
        subject="Reminder",
        html="<p>Soon</p>",
        idempotency_key="opptracker/abc/3/2027-01-01",
        http_post=fake_post,
        sleep_fn=lambda _s: None,
    )
    assert msg_id == "re_ok_456"
    assert len(attempts) == 2
    assert attempts[0][1]["Idempotency-Key"] == "opptracker/abc/3/2027-01-01"
    get_settings.cache_clear()


def test_failed_email_send_can_retry_next_run(db_session, monkeypatch):
    monkeypatch.setenv("ALERT_EMAIL", "me@example.com")
    get_settings.cache_clear()

    _setup_profile_and_opp(db_session, enabled=True, days_left=2)  # missed 3 → latest due is 3

    def fail_send(**_kwargs):
        raise RuntimeError("network down")

    r1 = send_due_email_reminders(db_session, today=date(2026, 12, 25), sender_fn=fail_send)
    assert r1["sent"] == 0
    assert len(r1["errors"]) == 1
    assert db_session.query(EmailLog).first().status == "failed"

    r2 = send_due_email_reminders(
        db_session,
        today=date(2026, 12, 25),
        sender_fn=lambda **_k: "re_retry_ok",
    )
    assert r2["sent"] == 1
    assert db_session.query(EmailLog).first().status == "sent"
    get_settings.cache_clear()
