"""Resend HTTP API email reminders with claim-before-send and Idempotency-Key."""

from datetime import date, datetime, timezone
import logging
import time
from typing import Any

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Action, EmailLog, Opportunity, Profile

logger = logging.getLogger(__name__)

REMINDER_OFFSETS = (7, 3, 1)
RESEND_EMAILS_URL = "https://api.resend.com/emails"


def latest_due_reminder_offset(days_left: int | None) -> int | None:
    """Return the single latest due reminder offset in (7, 3, 1).

    If a daily run was late or missed (e.g. days_left == 2), returns 3 instead
    of skipping or sending both 7 and 3.
    """
    if days_left is None or days_left < 0 or days_left > 7:
        return None
    due = [offset for offset in REMINDER_OFFSETS if days_left <= offset]
    return min(due) if due else None


def build_idempotency_key(opportunity_id: str, reminder_days: int, deadline: date) -> str:
    return f"opptracker/{opportunity_id}/{reminder_days}/{deadline.isoformat()}"


def send_email_via_resend(
    *,
    recipient: str,
    subject: str,
    html: str,
    idempotency_key: str,
    http_post=None,
    sleep_fn=time.sleep,
) -> str:
    """Send one email through Resend HTTP API with deterministic Idempotency-Key and retries."""
    settings = get_settings()
    if not settings.resend_api_key:
        raise RuntimeError("RESEND_API_KEY is not configured.")
    if not settings.alert_email:
        raise RuntimeError("ALERT_EMAIL is not configured.")
    if recipient.strip().lower() != settings.alert_email.strip().lower():
        raise ValueError("Refusing to send reminder email to an address other than ALERT_EMAIL.")

    headers = {
        "Authorization": f"Bearer {settings.resend_api_key}",
        "Content-Type": "application/json",
        "Idempotency-Key": idempotency_key,
    }
    payload = {
        "from": settings.resend_from or "onboarding@resend.dev",
        "to": [recipient.strip()],
        "subject": subject,
        "html": html,
    }

    post_fn = http_post or httpx.post
    last_exc: Exception | None = None

    for attempt in range(3):
        try:
            response = post_fn(RESEND_EMAILS_URL, headers=headers, json=payload, timeout=15.0)
            if response.status_code in {429, 500, 502, 503, 504}:
                last_exc = RuntimeError(
                    f"Resend transient error {response.status_code}: {response.text[:200]}"
                )
                if attempt < 2:
                    sleep_fn(1.0 * (attempt + 1))
                    continue
                raise last_exc
            if response.status_code >= 400:
                raise RuntimeError(
                    f"Resend rejected email ({response.status_code}): {response.text[:200]}"
                )
            data = response.json()
            return str(data.get("id", ""))
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            last_exc = exc
            if attempt < 2:
                sleep_fn(1.0 * (attempt + 1))
                continue
            raise

    raise last_exc or RuntimeError("Resend email send failed.")


def send_due_email_reminders(
    db: Session,
    *,
    today: date | None = None,
    sender_fn=None,
) -> dict[str, Any]:
    """Send at most one latest-due reminder per accepted & approved opportunity."""
    settings = get_settings()
    ref_today = today or datetime.now(timezone.utc).date()
    summary: dict[str, Any] = {"sent": 0, "skipped": 0, "errors": []}

    profile = db.query(Profile).first()
    if profile is None or not profile.email_reminders_enabled:
        return summary

    recipient = (profile.reminder_email or settings.alert_email or "").strip()
    if not recipient or not settings.alert_email:
        return summary
    if recipient.lower() != settings.alert_email.strip().lower():
        summary["errors"].append(
            "Reminder email does not match ALERT_EMAIL; skipped for safety."
        )
        return summary

    active_sender = sender_fn or send_email_via_resend
    opps = (
        db.query(Opportunity)
        .filter(Opportunity.status == "accepted", Opportunity.deadline.is_not(None))
        .all()
    )

    for opp in opps:
        approved_action = (
            db.query(Action)
            .filter(
                Action.opportunity_id == opp.id,
                Action.state.in_(("approved", "edited")),
            )
            .first()
        )
        if approved_action is None:
            summary["skipped"] += 1
            continue

        days_left = (opp.deadline - ref_today).days
        offset = latest_due_reminder_offset(days_left)
        if offset is None:
            summary["skipped"] += 1
            continue

        existing = (
            db.query(EmailLog)
            .filter(
                EmailLog.opportunity_id == opp.id,
                EmailLog.reminder_days == offset,
                EmailLog.deadline_date == opp.deadline,
            )
            .first()
        )
        if existing is not None and existing.status in {"sending", "sent"}:
            summary["skipped"] += 1
            continue

        idem_key = build_idempotency_key(opp.id, offset, opp.deadline)

        # Claim-before-send: commit row in DB before calling Resend HTTP API.
        if existing is None:
            log_row = EmailLog(
                opportunity_id=opp.id,
                reminder_days=offset,
                deadline_date=opp.deadline,
                recipient=recipient,
                idempotency_key=idem_key,
                status="sending",
            )
            db.add(log_row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                summary["skipped"] += 1
                continue
        else:
            log_row = existing
            log_row.status = "sending"
            log_row.last_error = None
            db.commit()

        subject = f"[OppTracker] {opp.title} due in {days_left} day{'s' if days_left != 1 else ''}"
        html = (
            f"<p><strong>{opp.title}</strong></p>"
            f"<p>Deadline: <strong>{opp.deadline.isoformat()}</strong> ({days_left} day(s) left).</p>"
            f"<p>Link: <a href='{opp.url}'>{opp.url}</a></p>"
            f"<p>Note: {approved_action.note or 'Check your required documents.'}</p>"
        )

        try:
            msg_id = active_sender(
                recipient=recipient,
                subject=subject,
                html=html,
                idempotency_key=idem_key,
            )
            log_row.status = "sent"
            log_row.provider_message_id = msg_id
            log_row.sent_at = datetime.now(timezone.utc)
            db.commit()
            summary["sent"] += 1
        except Exception as exc:
            log_row.status = "failed"
            log_row.last_error = str(exc)[:500]
            db.commit()
            summary["errors"].append(f"Email failed for {opp.id}: {exc}")

    return summary
