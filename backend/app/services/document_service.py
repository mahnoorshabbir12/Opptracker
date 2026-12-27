"""PDF validation, readability checking, expiry parsing, and document readiness."""

from datetime import date
from io import BytesIO
import re
from typing import Any

from sqlalchemy.orm import Session

from app.models import Document

MAX_DOCUMENT_BYTES = 2 * 1024 * 1024  # 2 MB strictly enforced on the server
PDF_MAGIC_BYTES = b"%PDF-"

_MAX_AGE_RE = re.compile(
    r"(?:older than|within|less than|no older than|not older than|last)\s+(\d+)\s+(month|months|year|years)",
    re.IGNORECASE,
)


def normalize_doc_type(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower()).replace("_", " ")


def validate_pdf_upload(filename: str, content_type: str | None, data: bytes) -> tuple[bool, str | None]:
    """Validate PDF magic bytes and size limit, then inspect readability.

    Returns `(is_readable, read_error)`.
    - Raises `ValueError` for non-PDF files.
    - Raises `OverflowError` for files larger than 2 MB.
    - A scanned PDF with 0 extracted text IS readable (`is_readable=True`).
    - Only corrupt or password-protected PDFs return `is_readable=False`.
    """
    if len(data) > MAX_DOCUMENT_BYTES:
        raise OverflowError(f"PDF exceeds maximum size of 2 MB ({len(data)} bytes).")

    lower_name = (filename or "").lower()
    if not (lower_name.endswith(".pdf") or (content_type or "").lower() == "application/pdf"):
        raise ValueError("Only PDF files are allowed.")

    if not data.startswith(PDF_MAGIC_BYTES):
        raise ValueError("File does not have a valid PDF header.")

    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted:
            return False, "Password-protected PDF cannot be read."
        if len(reader.pages) == 0:
            return False, "Corrupt PDF: contains zero pages."
        # Intentionally DO NOT require extracted text — scanned image PDFs are readable.
        return True, None
    except Exception as exc:
        return False, f"Corrupt PDF: {type(exc).__name__}"


def parse_max_age_months(notes_or_rule: str | None) -> int | None:
    """Extract max allowed document age in months from listing wording."""
    if not notes_or_rule:
        return None
    match = _MAX_AGE_RE.search(notes_or_rule)
    if not match:
        return None
    qty = int(match.group(1))
    unit = match.group(2).lower()
    return qty * 12 if "year" in unit else qty


def _age_in_months(issued_date: date, today: date) -> float:
    return (today - issued_date).days / 30.4375


def evaluate_documents_readiness(
    required_docs: list[str],
    uploaded_docs: list[dict[str, Any]],
    eligibility_notes: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Check required docs against uploaded Document metadata (never reads bytes/text!).

    Returns `{missing, unreadable, expired, needs_review}`.
    """
    ref_today = today or date.today()
    max_age_months = parse_max_age_months(eligibility_notes)
    notes_lower = (eligibility_notes or "").lower()

    by_type: dict[str, list[dict[str, Any]]] = {}
    for doc in uploaded_docs:
        key = normalize_doc_type(str(doc.get("doc_type") or ""))
        if key:
            by_type.setdefault(key, []).append(doc)

    missing: list[str] = []
    unreadable: list[str] = []
    expired: list[str] = []

    for req in required_docs:
        key = normalize_doc_type(req)
        if not key:
            continue
        matches = by_type.get(key) or []
        if not matches:
            missing.append(req.strip())
            continue

        # Pick newest readable match if multiple exist
        readable_matches = [m for m in matches if m.get("is_readable", True)]
        if not readable_matches:
            unreadable.append(req.strip())
            continue

        if max_age_months is not None and (key in notes_lower or "reference" in key and "reference" in notes_lower):
            newest = max(
                readable_matches,
                key=lambda m: m.get("issued_date") or date.min,
            )
            issued = newest.get("issued_date")
            if isinstance(issued, str):
                issued = date.fromisoformat(issued)
            if issued is None or _age_in_months(issued, ref_today) > max_age_months:
                expired.append(req.strip())

    return {
        "missing": missing,
        "unreadable": unreadable,
        "expired": expired,
        "needs_review": bool(unreadable or expired),
    }


def get_user_document_metadata(db: Session, user_id: str) -> list[dict[str, Any]]:
    """Return readiness metadata for one user's uploads without loading PDF bytes."""
    documents = (
        db.query(Document.doc_type, Document.issued_date, Document.is_readable)
        .filter(Document.user_id == user_id)
        .order_by(Document.updated_at.desc())
        .all()
    )
    return [
        {
            "doc_type": doc.doc_type,
            "issued_date": doc.issued_date,
            "is_readable": doc.is_readable,
        }
        for doc in documents
    ]
