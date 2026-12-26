import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import (
    clear_session_cookie,
    get_client_ip,
    get_session_payload,
    hash_password,
    login_rate_limiter,
    require_auth,
    set_session_cookie,
    verify_password,
    verify_password_hash,
)
from app.config import get_settings
from app.db import get_db
from app.models import Profile, User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["auth"])


def _user_dict(user: User) -> dict:
    return {"id": user.id, "email": user.email, "name": user.name}


class SignupRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=256)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        return v.strip()

    @field_validator("email")
    @classmethod
    def _norm_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Enter a valid email address.")
        return cleaned


class LoginRequest(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def _norm_email(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().lower()
        return cleaned or None


@router.post("/signup", status_code=status.HTTP_201_CREATED)
def signup(
    payload: SignupRequest,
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
            detail="Too many attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    existing = db.query(User).filter(User.email == payload.email).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=payload.email,
        name=payload.name or payload.email.split("@", 1)[0],
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.flush()
        db.add(
            Profile(
                user_id=user.id,
                degree="",
                semester=1,
                cgpa=None,
                nationality="",
                skills=[],
                interests=[],
                target_countries=[],
                documents_ready=[],
            )
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )
    db.refresh(user)

    login_rate_limiter.reset(client_ip)
    set_session_cookie(response, settings, user_id=user.id)
    return {"data": {"authenticated": True, "user": _user_dict(user)}}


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

    # Multi-user email + password login
    if payload.email:
        user = db.query(User).filter(User.email == payload.email).first()
        if user is None or not verify_password_hash(payload.password, user.password_hash):
            login_rate_limiter.record_failure(client_ip)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )
        login_rate_limiter.reset(client_ip)
        set_session_cookie(response, settings, user_id=user.id)
        return {"data": {"authenticated": True, "user": _user_dict(user)}}

    # Single-owner workspace password login (preserves legacy v1/v2 owner access)
    if not verify_password(payload.password, settings.app_password):
        login_rate_limiter.record_failure(client_ip)
        # TEMPORARY: remove after verifying client IP headers on Render after deploy.
        logger.warning(
            "Failed login attempt client_ip=%r cf_connecting_ip=%r x_forwarded_for=%r",
            client_ip,
            request.headers.get("cf-connecting-ip"),
            request.headers.get("x-forwarded-for"),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password",
        )

    login_rate_limiter.reset(client_ip)
    set_session_cookie(response, settings, user_id=None)
    return {"data": {"authenticated": True}}


@router.post("/logout")
def logout(response: Response) -> dict:
    settings = get_settings()
    clear_session_cookie(response, settings)
    return {"data": {"authenticated": False}}


@router.get("/session", dependencies=[Depends(require_auth)])
def get_session(request: Request, db: Session = Depends(get_db)) -> dict:
    payload = get_session_payload(request) or {}
    user_id = payload.get("user_id")
    if user_id:
        user = db.query(User).filter(User.id == str(user_id)).first()
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )
        return {"data": {"authenticated": True, "user": _user_dict(user)}}
    return {"data": {"authenticated": True}}


@router.get("/auth-status")
def auth_status(request: Request, db: Session = Depends(get_db)) -> dict:
    payload = get_session_payload(request)
    if not payload:
        return {"data": {"authenticated": False}}
    user_id = payload.get("user_id")
    if user_id:
        user = db.query(User).filter(User.id == str(user_id)).first()
        if user is None:
            return {"data": {"authenticated": False}}
        return {"data": {"authenticated": True, "user": _user_dict(user)}}
    return {"data": {"authenticated": True}}
