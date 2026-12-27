"""Tests for v2 Feature 3: PDF uploads in Neon, 2 MB limit, scanned vs corrupt/encrypted, expiry."""

from datetime import date, timedelta
from io import BytesIO

from pypdf import PdfWriter

from app.services.document_service import (
    MAX_DOCUMENT_BYTES,
    evaluate_documents_readiness,
    validate_pdf_upload,
)
from app.models import Document, Opportunity
from app.services.pipeline import evaluate_opportunity


def _login(client, db_session) -> None:
    from tests.helpers import OWNER_EMAIL, OWNER_PASSWORD, login, make_owner

    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)


def _make_blank_pdf_bytes() -> bytes:
    """Create a valid PDF with 1 blank page (simulates a scanned image-only PDF with 0 text)."""
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_encrypted_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret123")
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_document_routes_require_auth(client):
    assert client.get("/api/documents").status_code == 401
    assert client.delete("/api/documents/some-id").status_code == 401
    assert client.get("/api/documents/some-id/download").status_code == 401


def test_scanned_pdf_with_no_text_is_readable():
    data = _make_blank_pdf_bytes()
    is_readable, error = validate_pdf_upload("scan.pdf", "application/pdf", data)
    assert is_readable is True
    assert error is None


def test_corrupt_and_password_protected_pdfs_flagged_unreadable():
    corrupt_ok, corrupt_err = validate_pdf_upload("bad.pdf", "application/pdf", b"%PDF-1.4 garbage")
    assert corrupt_ok is False
    assert corrupt_err is not None

    enc_ok, enc_err = validate_pdf_upload("locked.pdf", "application/pdf", _make_encrypted_pdf_bytes())
    assert enc_ok is False
    assert "password" in (enc_err or "").lower()


def test_upload_rejects_non_pdf_and_over_2mb(client, db_session):
    _login(client, db_session)

    bad_ext = client.post(
        "/api/documents",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
        data={"doc_type": "cv"},
    )
    assert bad_ext.status_code == 400

    fake_pdf = client.post(
        "/api/documents",
        files={"file": ("fake.pdf", b"not actually a pdf", "application/pdf")},
        data={"doc_type": "cv"},
    )
    assert fake_pdf.status_code == 400

    oversized = b"%PDF-1.4" + (b"0" * (MAX_DOCUMENT_BYTES + 10))
    too_big = client.post(
        "/api/documents",
        files={"file": ("huge.pdf", oversized, "application/pdf")},
        data={"doc_type": "cv"},
    )
    assert too_big.status_code == 413


def test_document_upload_replace_download_delete_flow(client, db_session):
    _login(client, db_session)
    pdf_bytes = _make_blank_pdf_bytes()

    created = client.post(
        "/api/documents",
        files={"file": ("my_cv.pdf", pdf_bytes, "application/pdf")},
        data={"doc_type": "CV", "issued_date": "2026-11-01"},
    )
    assert created.status_code == 201
    doc = created.json()["data"]
    assert doc["doc_type"] == "cv"
    assert doc["is_readable"] is True
    assert "content" not in doc  # metadata list never leaks binary blobs

    listed = client.get("/api/documents")
    assert listed.status_code == 200
    assert len(listed.json()["data"]["items"]) == 1

    downloaded = client.get(f"/api/documents/{doc['id']}/download")
    assert downloaded.status_code == 200
    assert downloaded.headers.get("x-content-type-options") == "nosniff"
    assert downloaded.content == pdf_bytes

    replaced = client.put(
        f"/api/documents/{doc['id']}",
        files={"file": ("locked.pdf", _make_encrypted_pdf_bytes(), "application/pdf")},
        data={"issued_date": "2026-12-01"},
    )
    assert replaced.status_code == 200
    assert replaced.json()["data"]["is_readable"] is False

    deleted = client.delete(f"/api/documents/{doc['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/documents").json()["data"]["items"] == []


def test_readiness_flags_missing_unreadable_and_expired_reference_letter():
    today = date(2026, 12, 25)
    uploaded = [
        {"doc_type": "cv", "is_readable": True, "issued_date": today - timedelta(days=30)},
        {"doc_type": "transcript", "is_readable": False, "issued_date": today - timedelta(days=30)},
        {"doc_type": "reference letter", "is_readable": True, "issued_date": today - timedelta(days=400)},
    ]
    res = evaluate_documents_readiness(
        required_docs=["CV", "Transcript", "Reference Letter", "SOP"],
        uploaded_docs=uploaded,
        eligibility_notes="Reference letter must not be older than 12 months.",
        today=today,
    )
    assert res["missing"] == ["SOP"]
    assert res["unreadable"] == ["Transcript"]
    assert res["expired"] == ["Reference Letter"]
    assert res["needs_review"] is True


def test_pipeline_uses_uploaded_documents_instead_of_legacy_profile_checklist():
    result = evaluate_opportunity(
        deadline=date(2027, 1, 31),
        eligibility_rules={},
        required_docs=["CV"],
        opportunity_terms=["research"],
        profile={"documents_ready": ["CV"], "skills": [], "interests": []},
        uploaded_docs=[],
        today=date(2026, 12, 25),
    )
    assert result["missing_docs"] == ["CV"]
    assert result["score"] < 80


def test_opportunity_route_flags_expired_uploaded_document(client, db_session):
    from app.bootstrap import get_or_create_profile
    from tests.helpers import OWNER_EMAIL, OWNER_PASSWORD, login, make_owner

    owner = make_owner(db_session)
    profile = get_or_create_profile(db_session, owner.id)
    profile.documents_ready = ["reference letter"]  # legacy value must not satisfy readiness
    opportunity = Opportunity(
        user_id=owner.id,
        url="https://example.edu/fellowship",
        title="Research Fellowship",
        type="research",
        deadline=date.today() + timedelta(days=30),
        eligibility={"notes": "Reference letter must not be older than 12 months."},
        required_docs=["Reference Letter"],
        fit=0.5,
        score=60,
        status="new",
    )
    db_session.add(opportunity)
    db_session.add(
        Document(
            user_id=owner.id,
            doc_type="reference letter",
            filename="reference.pdf",
            content_type="application/pdf",
            size_bytes=8,
            content=b"%PDF-1.4",
            issued_date=date.today() - timedelta(days=400),
            is_readable=True,
        )
    )
    db_session.commit()
    login(client, OWNER_EMAIL, OWNER_PASSWORD)

    result = client.get("/api/opportunities").json()["data"]["items"][0]
    assert result["expired_docs"] == ["Reference Letter"]
    assert result["missing_docs"] == ["Reference Letter"]
    assert result["status"] == "needs_review"
