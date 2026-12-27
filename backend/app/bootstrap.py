"""Owner-controlled account bootstrap, demo seeding, and calendar assignment."""

from datetime import datetime, timezone
import re
import secrets
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import hash_password, verify_password_hash
from app.config import get_settings
from app.models import Action, Document, Opportunity, Profile, User

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_email(value: str) -> str:
    cleaned = (value or "").strip().lower()
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Enter a valid email address.")
    return cleaned


def _clean_calendar_id(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def get_or_create_profile(db: Session, user_id: str) -> Profile:
    """Return the single profile owned by `user_id` (never fall back to another user)."""
    profile = db.query(Profile).filter(Profile.user_id == user_id).first()
    if profile is None:
        profile = Profile(
            user_id=user_id,
            degree="",
            semester=1,
            cgpa=None,
            nationality="",
            skills=[],
            interests=[],
            target_countries=[],
            documents_ready=[],
        )
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return profile


def _set_password_if_changed(db: Session, user: User, password: str | None) -> bool:
    """Store only an scrypt hash; rotate session_valid_from whenever the hash changes."""
    if not password or verify_password_hash(password, user.password_hash):
        return False
    user.password_hash = hash_password(password)
    user.session_valid_from = _utc_now()
    return True


def sync_demo_listings(db: Session, demo_user: User) -> dict[str, int]:
    """Give the demo account a clean copy of the owner's public listings only.

    Excludes `email://` rows, all actions, calendar event IDs, documents, and
    contact/profile details. Idempotent across restarts.
    """
    settings = get_settings()
    owner = db.query(User).filter(User.role == "owner", User.is_active.is_(True)).first()
    if owner is None:
        return {"copied": 0, "removed": 0}

    owner_opps = (
        db.query(Opportunity)
        .filter(Opportunity.user_id == owner.id)
        .order_by(Opportunity.created_at.asc())
        .all()
    )
    public_urls: set[str] = set()
    copied = 0
    for opp in owner_opps:
        if opp.url.startswith("email://"):
            continue
        public_urls.add(opp.url)
        existing = (
            db.query(Opportunity)
            .filter(Opportunity.user_id == demo_user.id, Opportunity.url == opp.url)
            .first()
        )
        if existing is None:
            db.add(
                Opportunity(
                    user_id=demo_user.id,
                    url=opp.url,
                    title=opp.title,
                    type=opp.type,
                    deadline=opp.deadline,
                    eligibility=dict(opp.eligibility or {}),
                    required_docs=list(opp.required_docs or []),
                    fit=opp.fit,
                    score=opp.score,
                    status="new",
                )
            )
            copied += 1
        else:
            existing.title = opp.title
            existing.type = opp.type
            existing.deadline = opp.deadline
            existing.eligibility = dict(opp.eligibility or {})
            existing.required_docs = list(opp.required_docs or [])
            existing.fit = opp.fit
            existing.score = opp.score
            if existing.status in {"accepted", "approved"}:
                existing.status = "new"

    # Demo never keeps actions/calendar event IDs or documents.
    db.query(Action).filter(Action.user_id == demo_user.id).delete(synchronize_session=False)
    db.query(Document).filter(Document.user_id == demo_user.id).delete(synchronize_session=False)

    removed = 0
    stale = (
        db.query(Opportunity)
        .filter(Opportunity.user_id == demo_user.id)
        .all()
    )
    for opp in stale:
        if opp.url not in public_urls or opp.url.startswith("email://"):
            db.delete(opp)
            removed += 1
    db.commit()
    return {"copied": copied, "removed": removed}


def bootstrap_accounts(db: Session, *, sync_demo: bool = True) -> dict[str, Any]:
    """Idempotent owner/demo bootstrap driven strictly by environment variables."""
    settings = get_settings()
    owner_email = settings.normalized_owner_email
    result: dict[str, Any] = {"owner_created": False, "owner_password_updated": False, "demo_created": False}

    if owner_email:
        owner = db.query(User).filter(User.email == owner_email).first()
        if owner is None:
            password_hash = hash_password(settings.owner_password or secrets.token_urlsafe(32))
            owner = User(
                email=owner_email,
                name=owner_email.split("@", 1)[0],
                password_hash=password_hash,
                role="owner",
                is_active=True,
            )
            db.add(owner)
            db.commit()
            db.refresh(owner)
            result["owner_created"] = True
        else:
            owner.role = "owner"
            owner.is_active = True
        result["owner_password_updated"] = _set_password_if_changed(
            db, owner, settings.owner_password or None
        )
        db.commit()

        owner_profile = get_or_create_profile(db, owner.id)
        configured_calendar = _clean_calendar_id(settings.calendar_id)
        if (
            configured_calendar
            and owner_profile.calendar_id is None
            and db.query(Profile).filter(Profile.calendar_id == configured_calendar).first() is None
        ):
            owner_profile.calendar_id = configured_calendar
        if settings.alert_email and owner_email == settings.alert_email.strip().lower():
            owner_profile.email_verified = True
            if owner_profile.reminder_email is None:
                owner_profile.reminder_email = owner_email
        db.commit()

    demo_email = settings.demo_email.strip().lower()
    if demo_email and settings.demo_password:
        demo = db.query(User).filter(User.email == demo_email).first()
        if demo is None:
            demo = User(
                email=demo_email,
                name="Demo Student",
                password_hash=hash_password(settings.demo_password),
                role="demo",
                is_active=True,
            )
            db.add(demo)
            db.commit()
            db.refresh(demo)
            result["demo_created"] = True
        else:
            demo.role = "demo"
            demo.is_active = True
            _set_password_if_changed(db, demo, settings.demo_password)
        db.commit()

        demo_profile = get_or_create_profile(db, demo.id)
        demo_profile.degree = ""
        demo_profile.semester = 1
        demo_profile.cgpa = None
        demo_profile.nationality = ""
        demo_profile.skills = []
        demo_profile.interests = []
        demo_profile.target_countries = []
        demo_profile.documents_ready = []
        demo_profile.calendar_id = None
        demo_profile.email_verified = False
        demo_profile.email_reminders_enabled = False
        demo_profile.reminder_email = None
        db.commit()

        if sync_demo:
            result["demo_sync"] = sync_demo_listings(db, demo)

    return result


def create_account(
    db: Session,
    *,
    email: str,
    name: str,
    password: str,
    role: str = "user",
    calendar_id: str | None = None,
) -> User:
    """Owner-only account creation: password is always scrypt-hashed."""
    if role not in {"user", "demo"}:
        raise ValueError("role must be 'user' or 'demo'")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    norm_email = _normalize_email(email)
    if db.query(User).filter(User.email == norm_email).first() is not None:
        raise ValueError("An account with this email already exists.")

    calendar_id = _clean_calendar_id(calendar_id)
    if calendar_id and db.query(Profile).filter(Profile.calendar_id == calendar_id).first() is not None:
        raise ValueError("That calendar ID is already assigned to another account.")

    user = User(
        email=norm_email,
        name=(name or norm_email.split("@", 1)[0]).strip()[:120],
        password_hash=hash_password(password),
        role=role,
        is_active=True,
    )
    db.add(user)
    try:
        db.flush()
        db.add(Profile(user_id=user.id, calendar_id=calendar_id))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ValueError("An account with this email or calendar ID already exists.")
    db.refresh(user)
    return user


def assign_calendar(db: Session, user_id: str, calendar_id: str | None) -> Profile:
    """Owner-only calendar assignment, enforcing globally unique calendar IDs."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise ValueError("Account not found.")
    cleaned = _clean_calendar_id(calendar_id)
    profile = get_or_create_profile(db, user.id)
    if cleaned:
        conflict = (
            db.query(Profile)
            .filter(Profile.calendar_id == cleaned, Profile.user_id != user.id)
            .first()
        )
        if conflict is not None:
            raise ValueError("That calendar ID is already assigned to another account.")
    profile.calendar_id = cleaned
    db.commit()
    db.refresh(profile)
    return profile
