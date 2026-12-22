import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.auth import (
    clear_session_cookie,
    get_client_ip,
    is_authenticated,
    login_rate_limiter,
    require_auth,
    set_session_cookie,
    verify_password,
)
from app.config import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["auth"])


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response) -> dict:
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
    set_session_cookie(response, settings)
    return {"data": {"authenticated": True}}


@router.post("/logout")
def logout(response: Response) -> dict:
    settings = get_settings()
    clear_session_cookie(response, settings)
    return {"data": {"authenticated": False}}


@router.get("/session", dependencies=[Depends(require_auth)])
def get_session() -> dict:
    return {"data": {"authenticated": True}}


@router.get("/auth-status")
def auth_status(request: Request) -> dict:
    return {"data": {"authenticated": is_authenticated(request)}}
