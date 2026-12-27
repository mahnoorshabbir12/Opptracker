import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.auth import (
    clear_session_cookie,
    get_client_ip,
    get_current_user,
    login_rate_limiter,
    set_session_cookie,
    verify_password_hash,
)
from app.config import get_settings
from app.db import get_db
from app.models import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["auth"])


def _user_dict(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
    }


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def _norm_email(cls, v: str) -> str:
        return v.strip().lower()


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    client_ip = get_client_ip(request, settings)

    login_rate_limiter.max_attempts = settings.login_rate_limit_max_attempts
    login_rate_limiter.window_seconds = settings.login_rate_limit_window_seconds

    retry_after = login_rate_limiter.check(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.query(User).filter(User.email == payload.email).first()
    if (
        user is None
        or not user.is_active
        or not verify_password_hash(payload.password, user.password_hash)
    ):
        login_rate_limiter.record_failure(client_ip)
        logger.warning(
            "Failed login for email=%s client_ip=%s cf_connecting_ip=%r x_forwarded_for=%r",
            payload.email,
            client_ip,
            request.headers.get("cf-connecting-ip", ""),
            request.headers.get("x-forwarded-for", ""),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    login_rate_limiter.reset(client_ip)
    set_session_cookie(response, settings, user_id=user.id)
    return {"data": {"authenticated": True, "user": _user_dict(user)}}


@router.post("/logout")
def logout(response: Response) -> dict:
    clear_session_cookie(response, get_settings())
    return {"data": {"authenticated": False}}


@router.get("/session")
def get_session(current_user: User = Depends(get_current_user)) -> dict:
    return {"data": {"authenticated": True, "user": _user_dict(current_user)}}


@router.get("/auth-status")
def auth_status(request: Request, db: Session = Depends(get_db)) -> dict:
    try:
        user = get_current_user(request, db)
    except HTTPException:
        return JSONResponse({"data": {"authenticated": False}})
    return {"data": {"authenticated": True, "user": _user_dict(user)}}
