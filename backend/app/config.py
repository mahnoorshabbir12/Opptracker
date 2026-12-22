from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    cookie_secure: bool = True
    session_max_age_seconds: int = 60 * 60 * 24 * 7  # 7 days
    login_rate_limit_max_attempts: int = 5
    login_rate_limit_window_seconds: int = 60 * 15  # 15 minutes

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
