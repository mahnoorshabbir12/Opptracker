from datetime import date
from pathlib import Path
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.auth import get_session_payload, require_auth
from app.db import get_db
from app.models import Document
from app.services.document_service import (
    MAX_DOCUMENT_BYTES,
    normalize_doc_type,
    validate_pdf_upload,
)

router = APIRouter(
    prefix="/api",
    tags=["documents"],
    dependencies=[Depends(require_auth)],
)


def _session_user_id(request: Request) -> str | None:
    payload = get_session_payload(request) or {}
    uid = payload.get("user_id")
    return str(uid) if uid else None


def _scope_docs(query, user_id: str | None):
    if user_id is None:
        return query.filter(Document.user_id.is_(None))
    return query.filter(Document.user_id == user_id)


def _safe_filename(name: str | None) -> str:
    base = Path(name or "document.pdf").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned or 'document'}.pdf"
    return cleaned[:255]


def _to_metadata(doc: Document) -> dict:
    return {
        "id": doc.id,
        "doc_type": doc.doc_type,
        "filename": doc.filename,
        "content_type": doc.content_type,
        "size_bytes": doc.size_bytes,
        "issued_date": doc.issued_date.isoformat() if doc.issued_date else None,
        "is_readable": bool(doc.is_readable),
        "read_error": doc.read_error,
        "updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
    }


def _parse_issued_date(raw: str | None) -> date | None:
    if raw is None or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="issued_date must be YYYY-MM-DD",
        ) from exc


@router.get("/documents")
def list_documents(request: Request, db: Session = Depends(get_db)) -> dict:
    docs = _scope_docs(db.query(Document), _session_user_id(request)).order_by(Document.updated_at.desc()).all()
    return {"data": {"items": [_to_metadata(d) for d in docs]}}


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    doc_type: str = Form(...),
    issued_date: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    user_id = _session_user_id(request)
    # Read at most MAX_DOCUMENT_BYTES + 1 so huge uploads fail fast in memory
    data = await file.read(MAX_DOCUMENT_BYTES + 1)
    try:
        is_readable, read_error = validate_pdf_upload(
            filename=file.filename or "document.pdf",
            content_type=file.content_type,
            data=data,
        )
    except OverflowError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    doc = Document(
        user_id=user_id,
        doc_type=normalize_doc_type(doc_type),
        filename=_safe_filename(file.filename),
        content_type="application/pdf",
        size_bytes=len(data),
        issued_date=_parse_issued_date(issued_date),
        content=data,
        is_readable=is_readable,
        read_error=read_error,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return {"data": _to_metadata(doc)}


@router.put("/documents/{doc_id}")
async def replace_document(
    doc_id: str,
    request: Request,
    file: UploadFile | None = File(default=None),
    doc_type: str | None = Form(default=None),
    issued_date: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    doc = _scope_docs(db.query(Document).filter(Document.id == doc_id), _session_user_id(request)).first()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    if doc_type is not None and doc_type.strip():
        doc.doc_type = normalize_doc_type(doc_type)
    if issued_date is not None:
        doc.issued_date = _parse_issued_date(issued_date)

    if file is not None:
        data = await file.read(MAX_DOCUMENT_BYTES + 1)
        try:
            is_readable, read_error = validate_pdf_upload(
                filename=file.filename or doc.filename,
                content_type=file.content_type,
                data=data,
            )
        except OverflowError as exc:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        doc.filename = _safe_filename(file.filename or doc.filename)
        doc.size_bytes = len(data)
        doc.content = data
        doc.is_readable = is_readable
        doc.read_error = read_error

    db.commit()
    db.refresh(doc)
    return {"data": _to_metadata(doc)}


@router.get("/documents/{doc_id}/download")
def download_document(doc_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    doc = _scope_docs(db.query(Document).filter(Document.id == doc_id), _session_user_id(request)).first()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return Response(
        content=doc.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{doc.filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    doc = _scope_docs(db.query(Document).filter(Document.id == doc_id), _session_user_id(request)).first()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    db.delete(doc)
    db.commit()
    return {"data": {"deleted": True, "id": doc_id}}
