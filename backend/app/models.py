from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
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


class Profile(Base):
    __tablename__ = "profile"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    degree: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    semester: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    cgpa: Mapped[float | None] = mapped_column(Float, nullable=True)
    nationality: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    skills: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    interests: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    target_countries: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    documents_ready: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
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
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    url: Mapped[str] = mapped_column(String(2048), nullable=False, unique=True)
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
