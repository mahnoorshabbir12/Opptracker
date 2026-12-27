from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.bootstrap import get_or_create_profile
from app.config import get_settings
from app.db import get_db
from app.models import Profile, User
from app.schemas import ProfilePayload, ProfileResponse

router = APIRouter(
    prefix="/api",
    tags=["profile"],
    dependencies=[Depends(get_current_user)],
)


def _reminder_policy(user: User, profile: Profile) -> tuple[bool, str | None]:
    settings = get_settings()
    if user.role == "demo":
        return False, "Reminders are disabled for the demo account."
    if not profile.email_verified:
        return False, "Verify your email address before enabling reminders."
    if user.role == "owner":
        if not settings.alert_email:
            return False, "ALERT_EMAIL is not configured."
        return True, None
    if not settings.can_send_non_owner_reminders:
        return False, "Reminders are disabled until a verified Resend sending domain is configured."
    return True, None


def _to_response(profile: Profile, user: User) -> ProfileResponse:
    can_enable, reason = _reminder_policy(user, profile)
    reminders_enabled = bool(profile.email_reminders_enabled) and can_enable
    return ProfileResponse(
        id=profile.id,
        degree=profile.degree,
        semester=profile.semester,
        cgpa=profile.cgpa,
        nationality=profile.nationality,
        skills=list(profile.skills or []),
        interests=list(profile.interests or []),
        target_countries=list(profile.target_countries or []),
        documents_ready=list(profile.documents_ready or []),
        calendar_id=profile.calendar_id,
        email_verified=bool(profile.email_verified),
        is_owner=user.role == "owner",
        can_enable_reminders=can_enable,
        reminders_disabled_reason=reason if not can_enable else None,
        email_reminders_enabled=reminders_enabled,
        reminder_email=profile.reminder_email,
        updated_at=profile.updated_at,
    )


@router.get("/profile")
def get_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = get_or_create_profile(db, current_user.id)
    return {"data": _to_response(profile, current_user).model_dump(mode="json")}


@router.put("/profile")
def update_profile(
    payload: ProfilePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = get_or_create_profile(db, current_user.id)

    # Only the owner may assign calendar IDs; every ID must be globally unique.
    normalized_calendar = (payload.calendar_id or "").strip() or None
    if normalized_calendar != profile.calendar_id and current_user.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the owner can assign calendar IDs.",
        )
    if normalized_calendar and normalized_calendar != profile.calendar_id:
        conflict = (
            db.query(Profile)
            .filter(Profile.calendar_id == normalized_calendar, Profile.user_id != profile.user_id)
            .first()
        )
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="That calendar ID is already assigned to another account.",
            )

    can_enable, _ = _reminder_policy(current_user, profile)
    settings = get_settings()
    allowed_reminder_email = profile.reminder_email
    if can_enable and current_user.role != "demo":
        candidate = (payload.reminder_email or "").strip().lower() or None
        if current_user.role == "owner":
            allowed_reminder_email = (
                candidate
                if candidate and candidate == settings.alert_email.strip().lower()
                else profile.reminder_email
            )
        elif candidate and candidate == profile.reminder_email:
            allowed_reminder_email = candidate

    profile.degree = payload.degree
    profile.semester = payload.semester
    profile.cgpa = payload.cgpa
    profile.nationality = payload.nationality
    profile.skills = payload.skills
    profile.interests = payload.interests
    profile.target_countries = payload.target_countries
    profile.documents_ready = payload.documents_ready
    profile.calendar_id = normalized_calendar
    profile.email_reminders_enabled = bool(payload.email_reminders_enabled) and can_enable
    profile.reminder_email = allowed_reminder_email
    db.commit()
    db.refresh(profile)
    return {"data": _to_response(profile, current_user).model_dump(mode="json")}
