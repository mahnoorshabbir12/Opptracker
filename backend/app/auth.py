import base64
from collections import defaultdict, deque
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import secrets
import time

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db

SESSION_COOKIE_NAME = "opptracker_session"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1


class LoginRateLimiter:
    """In-memory sliding-window rate limiter keyed by client IP.

    Right fit for a single-user app on a single Render instance; no Redis needed.
    """

    def __init__(self, max_attempts: int = 5, window_seconds: int = 900) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._attempts[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def check(self, key: str) -> int | None:
        """Return seconds to wait if rate-limited, else None."""
        now = time.monotonic()
        bucket = self._prune(key, now)
        if len(bucket) >= self.max_attempts:
            retry_after = max(1, math.ceil(self.window_seconds - (now - bucket[0])))
            return retry_after
        return None

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        bucket = self._prune(key, now)
        bucket.append(now)

    def reset(self, key: str) -> None:
        self._attempts.pop(key, None)


login_rate_limiter = LoginRateLimiter()


def get_client_ip(request: Request, settings: Settings | None = None) -> str:
    """Read client IP safely.

    - On Render (behind Cloudflare), trust `CF-Connecting-IP` because Cloudflare
      sets it to the real connecting client IP.
    - Outside Render (local dev/tests), use the direct TCP connection address
      (`request.client.host`) and ignore forwarded headers completely.
    """
    cfg = settings or get_settings()
    if cfg.is_render:
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip:
            return cf_ip
    return request.client.host if request.client else "unknown"


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _sign(payload_b64: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return _b64_encode(digest)


def hash_password(password: str) -> str:
    """Hash a password with stdlib scrypt and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64_encode(salt)}${_b64_encode(derived)}"


def verify_password_hash(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash in constant time."""
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = _b64_decode(parts[4])
        expected = _b64_decode(parts[5])
    except (ValueError, TypeError):
        return False
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p)
    return hmac.compare_digest(derived, expected)


def create_session_token(settings: Settings, user_id: str) -> str:
    """Create a stateless HMAC-SHA256 signed session token: `<payload>.<sig>`.

    `iat` lets password resets / account migrations invalidate every older session
    without needing to rotate SESSION_SECRET (which is recommended too).
    """
    issued_at = int(time.time())
    payload: dict = {
        "authenticated": True,
        "user_id": user_id,
        "iat": issued_at,
        "exp": issued_at + settings.session_max_age_seconds,
    }
    payload_b64 = _b64_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = _sign(payload_b64, settings.session_secret)
    return f"{payload_b64}.{signature}"


def decode_session_token(token: str, settings: Settings) -> dict | None:
    """Verify HMAC signature (constant-time) and expiration, returning payload or None."""
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = _sign(payload_b64, settings.session_secret)
    if not hmac.compare_digest(sig_b64, expected_sig):
        return None

    try:
        payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None

    if not isinstance(payload, dict) or payload.get("authenticated") is not True:
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        return None
    return payload


def verify_session_token(token: str, settings: Settings) -> bool:
    return decode_session_token(token, settings) is not None


def set_session_cookie(response: Response, settings: Settings, user_id: str) -> None:
    token = create_session_token(settings, user_id=user_id)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_max_age_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def get_session_payload(request: Request, settings: Settings | None = None) -> dict | None:
    cfg = settings or get_settings()
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    return decode_session_token(token, cfg)


def is_authenticated(request: Request, settings: Settings | None = None) -> bool:
    return get_session_payload(request, settings) is not None


def require_auth(request: Request) -> None:
    """FastAPI dependency protecting private API routes."""
    if not is_authenticated(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )


def _as_utc_ts(value: datetime | None) -> int:
    if value is None:
        return 0
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp())


def get_current_user(request: Request, db: Session = Depends(get_db)):
    """Return the active authenticated User row; reject legacy/invalidated sessions."""
    from app.models import User

    payload = get_session_payload(request)
    if not payload or not payload.get("user_id") or not isinstance(payload.get("iat"), int):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    user = db.query(User).filter(User.id == str(payload["user_id"])).first()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    if payload["iat"] < _as_utc_ts(user.session_valid_from):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalidated; please log in again",
        )
    return user
