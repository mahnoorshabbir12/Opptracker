import os
import sys
from pathlib import Path

# Configure deterministic test environment before importing app modules.
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["OWNER_EMAIL"] = "owner@opptracker.test"
os.environ["OWNER_PASSWORD"] = "owner-test-pass-123"
os.environ["DEMO_EMAIL"] = "demo@opptracker.app"
os.environ["DEMO_PASSWORD"] = "demo-test-pass-123"
os.environ.setdefault("SESSION_SECRET", "test-session-signing-key-32bytes!!")
os.environ.setdefault("CRON_SECRET", "test-cron-secret")
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ["IMAP_ALLOWED_SENDERS"] = ""
os.environ["RESEND_API_KEY"] = ""
os.environ["ALERT_EMAIL"] = "owner@opptracker.test"
os.environ["RESEND_FROM"] = "onboarding@resend.dev"
os.environ["RESEND_DOMAIN_VERIFIED"] = "false"
os.environ["CALENDAR_ID"] = ""

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import login_rate_limiter
from app.config import get_settings
from app.db import Base, get_db
from app.main import create_app


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture()
def client(db_session):
    get_settings.cache_clear()
    login_rate_limiter._attempts.clear()

    app = create_app()

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    login_rate_limiter._attempts.clear()
