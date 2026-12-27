from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.bootstrap import assign_calendar, create_account
from app.db import get_db
from app.models import Profile, User
from app.schemas import AdminAssignCalendarRequest, AdminCreateAccountRequest

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(get_current_user)],
)


def _require_owner(current_user: User) -> None:
    if current_user.role != "owner":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner access required")


@router.get("/accounts")
def list_accounts(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    _require_owner(current_user)
    rows = (
        db.query(User, Profile)
        .outerjoin(Profile, Profile.user_id == User.id)
        .order_by(User.role, User.email)
        .all()
    )
    return {
        "data": {
            "items": [
                {
                    "id": user.id,
                    "email": user.email,
                    "name": user.name,
                    "role": user.role,
                    "is_active": bool(user.is_active),
                    "calendar_id": profile.calendar_id if profile else None,
                }
                for user, profile in rows
            ]
        }
    }


@router.post("/accounts", status_code=status.HTTP_201_CREATED)
def create_user_account(
    payload: AdminCreateAccountRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_owner(current_user)
    try:
        user = create_account(
            db,
            email=payload.email,
            name=payload.name,
            password=payload.password,
            role=payload.role,
            calendar_id=payload.calendar_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    return {
        "data": {
            "id": user.id,
            "email": user.email,
            "name": user.name,
            "role": user.role,
            "is_active": bool(user.is_active),
                "calendar_id": profile.calendar_id if profile else None,
        }
    }


@router.put("/accounts/{user_id}/calendar")
def set_user_calendar(
    user_id: str,
    payload: AdminAssignCalendarRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_owner(current_user)
    try:
        profile = assign_calendar(db, user_id, payload.calendar_id)
    except ValueError as exc:
        status_code = status.HTTP_404_NOT_FOUND if "not found" in str(exc).lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return {"data": {"user_id": profile.user_id, "calendar_id": profile.calendar_id}}
