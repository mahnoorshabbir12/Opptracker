"""Test helpers for owner-provisioned multi-user accounts."""

from app.auth import hash_password
from app.models import User

OWNER_EMAIL = "owner@opptracker.test"
OWNER_PASSWORD = "owner-test-pass-123"
DEMO_EMAIL = "demo@opptracker.app"
DEMO_PASSWORD = "demo-test-pass-123"
OWNER_CALENDAR_ID = "owner-calendar@group.calendar.google.com"


def make_user(db, *, email: str, password: str, role: str = "user", name: str = "") -> User:
    user = User(
        email=email.strip().lower(),
        name=name or email.split("@", 1)[0],
        password_hash=hash_password(password),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def make_owner(db) -> User:
    return make_user(db, email=OWNER_EMAIL, password=OWNER_PASSWORD, role="owner", name="Owner")


def login(client, email: str, password: str) -> dict:
    res = client.post("/api/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["data"]
