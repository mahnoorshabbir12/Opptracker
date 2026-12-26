from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_MARKERS = (
    "change-me",
    "changeme",
    "replace-me",
    "placeholder",
    "your-",
    "example",
    "todo",
    "default",
)


def _is_missing_or_placeholder(value: str | None) -> bool:
    if value is None:
        return True
    cleaned = value.strip().lower()
    if not cleaned:
        return True
    return any(marker in cleaned for marker in _PLACEHOLDER_MARKERS)


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database (Neon Postgres free tier)
    database_url: str = "sqlite:///./opptracker_dev.db"

    # External APIs (used in Days 2-10)
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    tavily_api_key: str = ""
    google_service_account_json: str = ""
    calendar_id: str = ""

    # Auth & cron secrets
    app_password: str = "change-me-in-env"
    session_secret: str = "change-me-to-a-long-random-secret"
    cron_secret: str = "change-me-to-another-long-random-secret"

    # Runtime settings
    environment: str = "development"
    render: str = ""  # Automatically set to "true" by Render
    cookie_secure: bool = True
    session_max_age_seconds: int = 60 * 60 * 24 * 7  # 7 days
    login_rate_limit_max_attempts: int = 5
    login_rate_limit_window_seconds: int = 60 * 15  # 15 minutes

    # v2: Email reminders (Resend HTTP API)
    resend_api_key: str = ""
    resend_from: str = "onboarding@resend.dev"
    alert_email: str = ""

    # v2: Gmail IMAP reading (dedicated forwarded-only inbox)
    # Disabled by default; MUST be explicitly turned on with IMAP_ENABLED=true.
    imap_enabled: bool = False
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    imap_email: str = ""
    imap_app_password: str = ""
    imap_folder: str = "INBOX"
    imap_allowed_senders: str = ""

    @property
    def allowed_imap_senders(self) -> set[str]:
        return {
            addr.strip().lower()
            for addr in self.imap_allowed_senders.split(",")
            if addr.strip()
        }

    @property
    def is_render(self) -> bool:
        return self.render.strip().lower() in {"1", "true", "yes"}

    @property
    def is_production(self) -> bool:
        # Treating Render as production ensures startup validation can't be bypassed
        # just because ENVIRONMENT is unset or left at its default.
        return self.is_render or self.environment.strip().lower() in {"prod", "production"}

    def validate_for_startup(self) -> None:
        """Fail fast at startup if required production secrets are missing or placeholders."""
        if not self.is_production:
            return

        invalid: list[str] = []
        for env_name, value in (
            ("APP_PASSWORD", self.app_password),
            ("SESSION_SECRET", self.session_secret),
            ("CRON_SECRET", self.cron_secret),
        ):
            if _is_missing_or_placeholder(value):
                invalid.append(env_name)

        if invalid:
            joined = ", ".join(invalid)
            raise RuntimeError(
                f"Startup aborted: missing or placeholder production secret(s): {joined}"
            )

    @property
    def normalized_database_url(self) -> str:
        """Ensure Postgres URLs use the psycopg v3 SQLAlchemy dialect."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+psycopg://", 1)
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
