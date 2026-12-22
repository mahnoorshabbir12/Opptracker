import base64
from collections import defaultdict, deque
import hashlib
import hmac
import json
import math
import time

from fastapi import HTTPException, Request, Response, status

from app.config import Settings, get_settings

SESSION_COOKIE_NAME = "opptracker_session"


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


def verify_password(candidate: str, expected: str) -> bool:
    """Constant-time password comparison to avoid timing side channels."""
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def create_session_token(settings: Settings) -> str:
    """Create a stateless HMAC-SHA256 signed session token: `<payload>.<sig>`."""
    payload = {
        "authenticated": True,
        "exp": int(time.time()) + settings.session_max_age_seconds,
    }
    payload_b64 = _b64_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = _sign(payload_b64, settings.session_secret)
    return f"{payload_b64}.{signature}"


def verify_session_token(token: str, settings: Settings) -> bool:
    """Verify HMAC signature (constant-time) and expiration of a session token."""
    parts = token.split(".")
    if len(parts) != 2:
        return False
    payload_b64, sig_b64 = parts
    expected_sig = _sign(payload_b64, settings.session_secret)
    if not hmac.compare_digest(sig_b64, expected_sig):
        return False

    try:
        payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False

    if not isinstance(payload, dict) or payload.get("authenticated") is not True:
        return False
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        return False
    return True


def set_session_cookie(response: Response, settings: Settings) -> None:
    token = create_session_token(settings)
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


def is_authenticated(request: Request, settings: Settings | None = None) -> bool:
    cfg = settings or get_settings()
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return False
    return verify_session_token(token, cfg)


def require_auth(request: Request) -> None:
    """FastAPI dependency protecting private API routes."""
    if not is_authenticated(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
