from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth import require_auth
from app.db import get_db
from app.models import Profile
from app.schemas import ProfilePayload, ProfileResponse

router = APIRouter(
    prefix="/api",
    tags=["profile"],
    dependencies=[Depends(require_auth)],
)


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


def get_or_create_profile(db: Session) -> Profile:
    profile = db.query(Profile).first()
    if profile is None:
        profile = Profile(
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
def get_profile(db: Session = Depends(get_db)) -> dict:
    profile = get_or_create_profile(db)
    return {"data": _to_response(profile).model_dump(mode="json")}


@router.put("/profile")
def update_profile(payload: ProfilePayload, db: Session = Depends(get_db)) -> dict:
    profile = get_or_create_profile(db)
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
