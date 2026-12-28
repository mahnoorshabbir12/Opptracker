from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

OpportunityType = Literal["internship", "scholarship", "research", "exchange", "other"]
OpportunityStatus = Literal["new", "needs_review", "accepted", "skipped", "closed"]
ActionState = Literal["pending", "approved", "edited", "rejected"]


def _clean_str_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in items:
        item = raw.strip()
        if not item:
            continue
        key = item.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    return cleaned


class ProfilePayload(BaseModel):
    degree: str = Field(default="", max_length=120)
    semester: int = Field(default=1, ge=1, le=16)
    cgpa: float | None = Field(default=None, ge=0.0, le=4.0)
    nationality: str = Field(default="", max_length=120)
    skills: list[str] = Field(default_factory=list, max_length=100)
    interests: list[str] = Field(default_factory=list, max_length=100)
    target_countries: list[str] = Field(default_factory=list, max_length=100)
    documents_ready: list[str] = Field(default_factory=list, max_length=100)
    calendar_id: str | None = Field(default=None, max_length=320)
    email_reminders_enabled: bool = False
    reminder_email: str | None = Field(default=None, max_length=320)

    @field_validator("degree", "nationality")
    @classmethod
    def _strip_text(cls, v: str) -> str:
        return v.strip()

    @field_validator("calendar_id")
    @classmethod
    def _strip_calendar(cls, v: str | None) -> str | None:
        return (v or "").strip() or None

    @field_validator("skills", "interests", "target_countries", "documents_ready")
    @classmethod
    def _dedupe_lists(cls, v: list[str]) -> list[str]:
        return _clean_str_list(v)


class ProfileResponse(ProfilePayload):
    id: str
    email_verified: bool = False
    is_owner: bool = False
    can_enable_reminders: bool = False
    reminders_disabled_reason: str | None = None
    updated_at: datetime | None = None


class AdminCreateAccountRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    name: str = Field(default="", max_length=120)
    password: str = Field(min_length=8, max_length=256)
    role: Literal["user", "demo"] = "user"
    calendar_id: str | None = Field(default=None, max_length=320)


class AdminAssignCalendarRequest(BaseModel):
    calendar_id: str | None = Field(default=None, max_length=320)


class EligibilityRules(BaseModel):
    degrees: list[str] = Field(default_factory=list)
    min_cgpa: float | None = Field(default=None, ge=0.0, le=4.0)
    nationalities: list[str] = Field(default_factory=list)
    country: str | None = None
    notes: str | None = None

    @field_validator("degrees", "nationalities", mode="before")
    @classmethod
    def _none_to_list(cls, v: Any) -> Any:
        return [] if v is None else v


class ExtractedOpportunity(BaseModel):
    """Structured output schema validated from Groq JSON responses."""

    title: str = Field(min_length=1, max_length=500)
    type: OpportunityType = "other"
    deadline: date | None = None
    eligibility: EligibilityRules = Field(default_factory=EligibilityRules)
    required_docs: list[str] = Field(default_factory=list)
    skills_interests: list[str] = Field(default_factory=list)
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("required_docs", "skills_interests", mode="before")
    @classmethod
    def _none_to_empty_list(cls, v: Any) -> Any:
        return [] if v is None else v

    @field_validator("title", "url")
    @classmethod
    def _trim(cls, v: str) -> str:
        return v.strip()

    @field_validator("required_docs", "skills_interests")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return _clean_str_list(v)


class OpportunityCreateRequest(BaseModel):
    url: str | None = Field(default=None, max_length=2048)
    text: str | None = Field(default=None, max_length=100_000)


class OpportunityPatchRequest(BaseModel):
    status: Literal["accepted", "skipped", "needs_review", "new", "closed"] | None = None
    deadline: date | None = None
    clear_deadline: bool = False
    is_favorite: bool | None = None
    application_stage: Literal[
        "not_started", "preparing", "submitted", "interview", "decision_received"
    ] | None = None
    notes: str | None = Field(default=None, max_length=2000)
    preparation_seconds: int | None = Field(default=None, ge=0, le=10_000_000)


class OpportunityResponse(BaseModel):
    id: str
    url: str
    title: str
    type: str
    deadline: date | None = None
    days_left: int | None = None
    eligibility: dict[str, Any] = Field(default_factory=dict)
    required_docs: list[str] = Field(default_factory=list)
    missing_docs: list[str] = Field(default_factory=list)
    unreadable_docs: list[str] = Field(default_factory=list)
    expired_docs: list[str] = Field(default_factory=list)
    fit: float | None = None
    score: float | None = None
    urgency: str | None = None
    status: str
    is_favorite: bool = False
    application_stage: str = "not_started"
    notes: str = ""
    preparation_seconds: int = 0
    preparation_started_at: datetime | None = None
    source_checked_at: datetime | None = None
    updated_at: datetime | None = None


class ProposedEvent(BaseModel):
    summary: str
    date: date
    offset_days: int
    description: str = ""


class ActionResponse(BaseModel):
    id: str
    opportunity_id: str
    opportunity_title: str | None = None
    opportunity_url: str | None = None
    proposed_events: list[dict[str, Any]] = Field(default_factory=list)
    note: str = ""
    state: str
    thread_id: str | None = None
    calendar_event_ids: list[str] = Field(default_factory=list)
    updated_at: datetime | None = None


class ActionDecisionRequest(BaseModel):
    decision: Literal["approve", "edit", "reject"]
    note: str | None = Field(default=None, max_length=2000)
    proposed_events: list[ProposedEvent] | None = None
