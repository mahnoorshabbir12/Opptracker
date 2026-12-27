"""Dedicated forwarded-only Gmail IMAP reader.

Security guarantees:
- Reads ONLY messages whose sender matches IMAP_ALLOWED_SENDERS.
- NEVER opens, saves, or decodes attachments.
- Treats email text strictly as untrusted data (<PAGE_DATA> boundary).
- Every extracted URL passes through validate_public_url() (SSRF guard).
- Records Message-ID in processed_email ONLY after processing succeeds.
"""

from email import message_from_bytes
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr
import hashlib
import imaplib
import logging
import re
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Opportunity, ProcessedEmail, User
from app.services.extractor import (
    DailyBudgetExhaustedError,
    MAX_EXTRACTION_CHARS,
    consume_daily_groq_tokens,
    estimate_tokens,
    extract_opportunity_from_text,
    strip_html_to_main_text,
)
from app.services.pipeline import evaluate_opportunity
from app.services.document_service import get_user_document_metadata
from app.services.url_guard import UnsafeURLError, validate_public_url

logger = logging.getLogger(__name__)

MAX_EMAILS_PER_RUN = 10
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)

_NON_OPPORTUNITY_SUBJECT_RE = re.compile(
    r"\b(password\s+reset|reset\s+your\s+password|login\s+alert|sign[- ]?in\s+alert|"
    r"new\s+login|verification\s+code|one[- ]?time\s+password|otp|2fa|security\s+alert|"
    r"receipt|invoice|order\s+confirmation|billing|subscription\s+renewed|"
    r"bank\s+statement|payment\s+received|delivery\s+update)\b",
    re.IGNORECASE,
)

_OPPORTUNITY_KEYWORD_RE = re.compile(
    r"\b(scholarship|internship|fellowship|research\s+program(?:me)?|exchange\s+program(?:me)?|"
    r"summer\s+student|summer\s+school|funded|stipend|grant|apply\s+by|application\s+deadline)\b",
    re.IGNORECASE,
)


def is_likely_opportunity_email(subject: str, body: str) -> bool:
    """Reject obvious non-opportunity emails (auth alerts, resets, receipts) before LLM calls."""
    subj = (subject or "").strip()
    if _NON_OPPORTUNITY_SUBJECT_RE.search(subj):
        return False
    combined = f"{subj}\n{body or ''}"
    return bool(_OPPORTUNITY_KEYWORD_RE.search(combined))


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def extract_safe_email_body(msg: Message) -> str:
    """Extract plain-text body (or stripped HTML fallback), strictly skipping attachments."""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            disposition = (part.get_content_disposition() or "").lower()
            if disposition == "attachment" or part.get_filename():
                # Security rule: NEVER open, save, or decode attachments.
                continue
            ctype = part.get_content_type().lower()
            if ctype == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    plain_parts.append(payload.decode(charset, errors="replace"))
            elif ctype == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    html_parts.append(payload.decode(charset, errors="replace"))
    else:
        disposition = (msg.get_content_disposition() or "").lower()
        if disposition != "attachment" and not msg.get_filename():
            payload = msg.get_payload(decode=True)
            if payload:
                charset = msg.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
                if msg.get_content_type().lower() == "text/html":
                    html_parts.append(text)
                else:
                    plain_parts.append(text)

    if plain_parts:
        return "\n".join(plain_parts).strip()[:MAX_EXTRACTION_CHARS]
    if html_parts:
        return strip_html_to_main_text("\n".join(html_parts), max_chars=MAX_EXTRACTION_CHARS)
    return ""


def _extract_first_safe_url(text: str, message_id: str, url_validator=None) -> str:
    """Return the first public http(s) URL that passes SSRF validation, else email:// hash."""
    validator = url_validator or validate_public_url
    for match in _URL_RE.findall(text):
        cleaned = match.rstrip(".,;:")
        try:
            return validator(cleaned)
        except UnsafeURLError:
            continue
    digest = hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:16]
    return f"email://{digest}"


def fetch_raw_messages_imap(
    max_messages: int = MAX_EMAILS_PER_RUN,
    allowed_senders: set[str] | None = None,
) -> list[bytes]:
    """Fetch recent raw messages from allowed senders ONLY without touching other mail.

    Privacy/safety guarantees (safe even on a shared existing inbox):
    - Opens mailbox with `readonly=True` (never deletes, moves, or modifies flags).
    - Uses server-side `IMAP SEARCH FROM "<sender>"` for each allowlisted address
      (never `SEARCH ALL`, so other messages' bodies are never downloaded).
    - Fetches with `(BODY.PEEK[])` so nothing is ever marked as read.
    """
    settings = get_settings()
    if not settings.imap_email or not settings.imap_app_password:
        return []

    allowlist = allowed_senders if allowed_senders is not None else settings.allowed_imap_senders
    if not allowlist:
        return []

    raw_list: list[bytes] = []
    seen_uids: set[bytes] = set()
    mail = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
    try:
        mail.login(settings.imap_email, settings.imap_app_password)
        mail.select(settings.imap_folder or "INBOX", readonly=True)

        matched_ids: list[bytes] = []
        for sender in sorted(allowlist):
            safe_sender = sender.replace('"', "").replace("\\", "").strip()
            if not safe_sender:
                continue
            status, data = mail.search(None, "FROM", f'"{safe_sender}"')
            if status != "OK" or not data or not data[0]:
                continue
            for mid in data[0].split():
                if mid not in seen_uids:
                    seen_uids.add(mid)
                    matched_ids.append(mid)

        # Fetch newest matches first, capped at max_messages, using BODY.PEEK[]
        for mid in sorted(matched_ids, key=lambda x: int(x), reverse=True)[:max_messages]:
            st, msg_data = mail.fetch(mid, "(BODY.PEEK[])")
            if st != "OK" or not msg_data:
                continue
            for part in msg_data:
                if isinstance(part, tuple) and isinstance(part[1], (bytes, bytearray)):
                    raw_list.append(bytes(part[1]))
                    break
    finally:
        try:
            mail.logout()
        except Exception:
            pass
    return raw_list


def process_forwarded_emails(
    db: Session,
    profile_dict: dict[str, Any],
    *,
    user_id: str | None = None,
    fetch_fn=None,
    extract_fn=None,
    url_validator=None,
    allowed_senders: set[str] | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """Process forwarded emails into the owner's opportunities ONLY (owner-only, off by default)."""
    settings = get_settings()
    is_enabled = enabled if enabled is not None else settings.imap_enabled
    allowlist = allowed_senders if allowed_senders is not None else settings.allowed_imap_senders
    summary: dict[str, Any] = {"checked": 0, "added": 0, "skipped": 0, "errors": []}

    if not is_enabled:
        return summary
    if not allowlist:
        return summary

    owner = db.query(User).filter(User.role == "owner", User.is_active.is_(True)).first()
    if owner is None or user_id != owner.id:
        summary["errors"].append("Gmail reading is owner-only; skipped.")
        return summary

    active_fetch = fetch_fn or fetch_raw_messages_imap
    active_extract = extract_fn or extract_opportunity_from_text
    validator = url_validator or validate_public_url
    uploaded_docs = get_user_document_metadata(db, owner.id)

    try:
        raw_messages = active_fetch()
    except Exception as exc:
        summary["errors"].append(f"IMAP fetch failed: {exc}")
        return summary

    for raw in raw_messages:
        summary["checked"] += 1
        msg = message_from_bytes(raw)
        _, sender_addr = parseaddr(msg.get("From") or "")
        sender_norm = sender_addr.strip().lower()

        if sender_norm not in allowlist:
            summary["skipped"] += 1
            continue

        subject = _decode_mime_header(msg.get("Subject"))
        message_id = (msg.get("Message-ID") or "").strip()
        if not message_id:
            message_id = f"hash:{hashlib.sha256(raw).hexdigest()}"

        already = (
            db.query(ProcessedEmail)
            .filter(ProcessedEmail.user_id == owner.id, ProcessedEmail.message_id == message_id)
            .first()
        )
        if already is not None:
            summary["skipped"] += 1
            continue

        body = extract_safe_email_body(msg)
        if not body:
            summary["skipped"] += 1
            continue

        if not is_likely_opportunity_email(subject, body):
            summary["skipped"] += 1
            continue

        combined_text = f"Subject: {subject}\n\n{body}"[:MAX_EXTRACTION_CHARS]
        source_url = _extract_first_safe_url(combined_text, message_id, url_validator=validator)

        try:
            consume_daily_groq_tokens(db, estimate_tokens(combined_text) + 600, user_id=owner.id)
            extracted = active_extract(text=combined_text, url=source_url)
        except DailyBudgetExhaustedError as exc:
            summary["errors"].append(str(exc))
            break
        except Exception as exc:
            # Do NOT record Message-ID on failure so next run can retry!
            summary["errors"].append(f"Email extraction failed ({subject[:40]}): {exc}")
            continue

        # Validate any URL returned by the LLM through the SSRF guard as well.
        final_url = extracted.url or source_url
        if final_url.startswith(("http://", "https://")):
            try:
                final_url = validator(final_url)
            except UnsafeURLError:
                final_url = source_url

        existing_opp = (
            db.query(Opportunity)
            .filter(Opportunity.user_id == owner.id, Opportunity.url == final_url)
            .first()
        )
        outcome = "duplicate"
        opp_id: str | None = existing_opp.id if existing_opp else None

        if existing_opp is None:
            evaluated = evaluate_opportunity(
                deadline=extracted.deadline,
                eligibility_rules=extracted.eligibility.model_dump(mode="json"),
                required_docs=extracted.required_docs,
                opportunity_terms=extracted.skills_interests or [extracted.title, extracted.type],
                profile=profile_dict,
                uploaded_docs=uploaded_docs,
            )
            opp = Opportunity(
                user_id=owner.id,
                url=final_url,
                title=extracted.title,
                type=extracted.type,
                deadline=extracted.deadline,
                eligibility=extracted.eligibility.model_dump(mode="json"),
                required_docs=extracted.required_docs,
                fit=evaluated["fit"],
                score=evaluated["score"],
                status=evaluated["status"],
            )
            db.add(opp)
            db.flush()
            opp_id = opp.id
            outcome = "needs_review" if opp.status == "needs_review" else "added"
            summary["added"] += 1

        # Record Message-ID ONLY AFTER processing succeeds.
        db.add(
            ProcessedEmail(
                user_id=owner.id,
                message_id=message_id,
                subject=subject[:500],
                sender=sender_norm[:320],
                outcome=outcome,
                opportunity_id=opp_id,
            )
        )
        db.commit()

    return summary
