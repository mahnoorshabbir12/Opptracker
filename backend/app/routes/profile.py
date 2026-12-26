from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import get_session_payload, require_auth
from app.db import get_db
from app.models import Profile
from app.schemas import ProfilePayload, ProfileResponse

router = APIRouter(
    prefix="/api",
    tags=["profile"],
    dependencies=[Depends(require_auth)],
)


def _session_user_id(request: Request) -> str | None:
    payload = get_session_payload(request) or {}
    uid = payload.get("user_id")
    return str(uid) if uid else None


def _to_response(profile: Profile) -> ProfileResponse:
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
        email_reminders_enabled=bool(profile.email_reminders_enabled),
        reminder_email=profile.reminder_email,
        updated_at=profile.updated_at,
    )


def get_or_create_profile(db: Session, user_id: str | None = None) -> Profile:
    query = db.query(Profile)
    if user_id is None:
        query = query.filter(Profile.user_id.is_(None))
    else:
        query = query.filter(Profile.user_id == user_id)
    profile = query.first()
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


@router.get("/profile")
def get_profile(request: Request, db: Session = Depends(get_db)) -> dict:
    profile = get_or_create_profile(db, user_id=_session_user_id(request))
    return {"data": _to_response(profile).model_dump(mode="json")}


@router.put("/profile")
def update_profile(payload: ProfilePayload, request: Request, db: Session = Depends(get_db)) -> dict:
    profile = get_or_create_profile(db, user_id=_session_user_id(request))
    profile.degree = payload.degree
    profile.semester = payload.semester
    profile.cgpa = payload.cgpa
    profile.nationality = payload.nationality
    profile.skills = payload.skills
    profile.interests = payload.interests
    profile.target_countries = payload.target_countries
    profile.documents_ready = payload.documents_ready
    profile.email_reminders_enabled = payload.email_reminders_enabled
    profile.reminder_email = (payload.reminder_email or "").strip() or None
    db.commit()
    db.refresh(profile)
    return {"data": _to_response(profile).model_dump(mode="json")}
