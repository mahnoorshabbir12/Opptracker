from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

# Use real JSONB on Postgres (Neon) while keeping SQLite compatibility for fast unit tests.
JSONType = JSON().with_variant(JSONB(), "postgresql")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_str() -> str:
    return str(uuid4())


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )


class Profile(Base):
    __tablename__ = "profile"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    degree: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    semester: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    cgpa: Mapped[float | None] = mapped_column(Float, nullable=True)
    nationality: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    skills: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    interests: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    target_countries: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    documents_ready: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    email_reminders_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    reminder_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )


class Opportunity(Base):
    __tablename__ = "opportunity"
    __table_args__ = (
        CheckConstraint(
            "status IN ('new', 'needs_review', 'accepted', 'skipped', 'closed')",
            name="ck_opportunity_status",
        ),
        UniqueConstraint("user_id", "url", name="uq_opportunity_user_url"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    type: Mapped[str] = mapped_column(String(80), nullable=False, default="other")
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    eligibility: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    required_docs: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    fit: Mapped[float | None] = mapped_column(Float, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="new", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )

    actions: Mapped[list["Action"]] = relationship(
        back_populates="opportunity",
        cascade="all, delete-orphan",
    )


class Action(Base):
    __tablename__ = "action"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    opportunity_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("opportunity.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    proposed_events: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    thread_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    calendar_event_ids: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )

    opportunity: Mapped[Opportunity] = relationship(back_populates="actions")


class RunLog(Base):
    __tablename__ = "run_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    trigger: Mapped[str] = mapped_column(
        String(16), nullable=False, default="scheduled", server_default="scheduled", index=True
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="running", server_default="running"
    )
    searches_used: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    added: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )


class GroqUsage(Base):
    """Persists daily Groq token usage so container restarts never reset the cap."""

    __tablename__ = "groq_usage"

    usage_date: Mapped[date] = mapped_column(Date, primary_key=True)
    tokens_used: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )


class EmailLog(Base):
    """Claim-before-send log preventing duplicate email reminders."""

    __tablename__ = "email_log"
    __table_args__ = (
        UniqueConstraint(
            "opportunity_id",
            "reminder_days",
            "deadline_date",
            name="uq_email_log_opp_offset_deadline",
        ),
        CheckConstraint(
            "reminder_days IN (7, 3, 1)",
            name="ck_email_log_reminder_days",
        ),
        CheckConstraint(
            "status IN ('sending', 'sent', 'failed')",
            name="ck_email_log_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    opportunity_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("opportunity.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reminder_days: Mapped[int] = mapped_column(Integer, nullable=False)
    deadline_date: Mapped[date] = mapped_column(Date, nullable=False)
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="sending")
    provider_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )


class Document(Base):
    """Uploaded student PDF documents (max 2 MB, never sent to Groq)."""

    __tablename__ = "document"
    __table_args__ = (
        CheckConstraint(
            "size_bytes >= 0 AND size_bytes <= 2097152",
            name="ck_document_size_limit",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    doc_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(100), nullable=False, default="application/pdf"
    )
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    issued_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    is_readable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    read_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )


class ProcessedEmail(Base):
    """Tracks successfully processed forwarded emails by Message-ID."""

    __tablename__ = "processed_email"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    message_id: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    subject: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    sender: Mapped[str] = mapped_column(String(320), nullable=False, default="")
    outcome: Mapped[str] = mapped_column(String(32), nullable=False, default="added")
    opportunity_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("opportunity.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, server_default=func.now()
    )
