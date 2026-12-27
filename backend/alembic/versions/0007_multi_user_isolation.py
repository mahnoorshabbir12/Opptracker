"""Strict multi-user isolation: owner backfill, per-user constraints, calendars, quotas.

Revision ID: 0007_multi_user_isolation
Revises: 0006_multi_user_auth
Create Date: 2026-12-26
"""

import os
import secrets
from datetime import datetime, timezone
from uuid import uuid4
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.auth import hash_password

revision: str = "0007_multi_user_isolation"
down_revision: Union[str, None] = "0006_multi_user_auth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_GLOBAL_GROQ_USER = ""


def _owner_email() -> str:
    return (os.getenv("OWNER_EMAIL") or os.getenv("ALERT_EMAIL") or "owner@opptracker.local").strip().lower()


def _demo_email() -> str:
    return (os.getenv("DEMO_EMAIL") or "demo@opptracker.app").strip().lower()


def _configured_calendar_id() -> str | None:
    raw = (os.getenv("CALENDAR_ID") or "").strip()
    markers = ("change-me", "changeme", "replace-me", "placeholder", "your-", "example")
    if not raw or any(m in raw.lower() for m in markers):
        return None
    return raw


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    owner_email = _owner_email()
    demo_email = _demo_email()

    # 1. User roles, active flag, and session invalidation timestamp.
    op.add_column("users", sa.Column("role", sa.String(length=16), nullable=True, server_default="user"))
    op.add_column("users", sa.Column("is_active", sa.Boolean(), nullable=True, server_default=sa.true()))
    op.add_column(
        "users",
        sa.Column("session_valid_from", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
    )
    op.create_check_constraint("ck_users_role", "users", "role IN ('owner', 'user', 'demo')")

    # 2. New ownership / calendar / verification columns (nullable until backfill).
    op.add_column("profile", sa.Column("calendar_id", sa.String(length=320), nullable=True))
    op.add_column(
        "profile",
        sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    for table in ("action", "run_log", "email_log", "processed_email"):
        op.add_column(table, sa.Column("user_id", sa.String(length=36), nullable=True))
    op.add_column(
        "groq_usage",
        sa.Column("user_id", sa.String(length=36), nullable=False, server_default=""),
    )

    # 3. Ensure the owner account exists and owns all legacy unowned rows.
    owner = bind.execute(
        sa.text("SELECT id FROM users WHERE email = :email"), {"email": owner_email}
    ).first()
    if owner is None:
        owner_id = str(uuid4())
        seed_password = os.getenv("OWNER_PASSWORD") or secrets.token_urlsafe(32)
        bind.execute(
            sa.text(
                "INSERT INTO users (id, email, name, password_hash, role, is_active, session_valid_from, created_at, updated_at) "
                "VALUES (:id, :email, :name, :password_hash, 'owner', true, :now, :now, :now)"
            ),
            {
                "id": owner_id,
                "email": owner_email,
                "name": owner_email.split("@", 1)[0],
                "password_hash": hash_password(seed_password),
                "now": now,
            },
        )
    else:
        owner_id = str(owner[0])
        bind.execute(
            sa.text("UPDATE users SET role = 'owner', is_active = true WHERE id = :id"),
            {"id": owner_id},
        )

    # Backfill unowned rows to the owner (preserving every existing listing, doc, run, etc.).
    for table in ("profile", "opportunity", "document"):
        bind.execute(
            sa.text(f"UPDATE {table} SET user_id = :owner WHERE user_id IS NULL"),
            {"owner": owner_id},
        )

    # Actions inherit ownership from their opportunity.
    bind.execute(
        sa.text(
            "UPDATE action SET user_id = (SELECT opportunity.user_id FROM opportunity "
            "WHERE opportunity.id = action.opportunity_id) WHERE user_id IS NULL"
        )
    )
    bind.execute(
        sa.text("UPDATE action SET user_id = :owner WHERE user_id IS NULL"),
        {"owner": owner_id},
    )
    for table in ("run_log", "email_log", "processed_email"):
        bind.execute(
            sa.text(f"UPDATE {table} SET user_id = :owner WHERE user_id IS NULL"),
            {"owner": owner_id},
        )

    # Existing Groq usage rows represent the global counter.
    bind.execute(sa.text("UPDATE groq_usage SET user_id = :g WHERE user_id IS NULL OR user_id = ''"), {"g": _GLOBAL_GROQ_USER})

    # Namespace legacy LangGraph approval threads under the owner so no other user can resume them.
    old_thread_rows = bind.execute(
        sa.text("SELECT id, thread_id FROM action WHERE thread_id LIKE 'opp-%'")
    ).fetchall()
    for action_id, old_thread in old_thread_rows:
        new_thread = f"user-{owner_id}:{old_thread}"
        bind.execute(
            sa.text("UPDATE action SET thread_id = :new_thread WHERE id = :id"),
            {"new_thread": new_thread, "id": action_id},
        )
        for checkpoint_table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            if bind.dialect.has_table(bind, checkpoint_table):
                bind.execute(
                    sa.text(
                        f"UPDATE {checkpoint_table} SET thread_id = :new_thread WHERE thread_id = :old_thread"
                    ),
                    {"new_thread": new_thread, "old_thread": old_thread},
                )

    # Owner may keep their existing calendar from env (unique across all profiles).
    configured_calendar = _configured_calendar_id()
    if configured_calendar:
        conflict = bind.execute(
            sa.text("SELECT 1 FROM profile WHERE calendar_id = :cid AND user_id <> :owner"),
            {"cid": configured_calendar, "owner": owner_id},
        ).first()
        if conflict is None:
            bind.execute(
                sa.text(
                    "UPDATE profile SET calendar_id = :cid WHERE user_id = :owner AND calendar_id IS NULL"
                ),
                {"cid": configured_calendar, "owner": owner_id},
            )

    # Invalidate ALL pre-existing sessions and deactivate unknown accounts.
    bind.execute(sa.text("UPDATE users SET session_valid_from = :now"), {"now": now})
    bind.execute(
        sa.text("UPDATE users SET is_active = false WHERE email NOT IN (:owner, :demo)"),
        {"owner": owner_email, "demo": demo_email},
    )

    # Clean any existing demo account immediately: no documents, actions, or contact details.
    demo = bind.execute(
        sa.text("SELECT id FROM users WHERE email = :email"), {"email": demo_email}
    ).first()
    if demo is not None:
        demo_id = str(demo[0])
        bind.execute(sa.text("DELETE FROM document WHERE user_id = :uid"), {"uid": demo_id})
        bind.execute(sa.text("DELETE FROM action WHERE user_id = :uid"), {"uid": demo_id})
        bind.execute(sa.text("DELETE FROM opportunity WHERE user_id = :uid"), {"uid": demo_id})
        bind.execute(
            sa.text(
                "UPDATE profile SET degree = '', semester = 1, cgpa = NULL, nationality = '', "
                "skills = '[]', interests = '[]', target_countries = '[]', documents_ready = '[]', "
                "calendar_id = NULL, email_verified = false, email_reminders_enabled = false, "
                "reminder_email = NULL WHERE user_id = :uid"
            ),
            {"uid": demo_id},
        )
        bind.execute(
            sa.text("UPDATE users SET role = 'demo', is_active = true WHERE id = :uid"),
            {"uid": demo_id},
        )

    # Demo password is reset strictly from DEMO_PASSWORD (never the legacy password).
    demo_password = os.getenv("DEMO_PASSWORD") or ""
    if demo_password:
        if demo is None:
            demo_id = str(uuid4())
            bind.execute(
                sa.text(
                    "INSERT INTO users (id, email, name, password_hash, role, is_active, session_valid_from, created_at, updated_at) "
                    "VALUES (:id, :email, 'Demo Student', :password_hash, 'demo', true, :now, :now, :now)"
                ),
                {
                    "id": demo_id,
                    "email": demo_email,
                    "password_hash": hash_password(demo_password),
                    "now": now,
                },
            )
        else:
            bind.execute(
                sa.text(
                    "UPDATE users SET password_hash = :hash, role = 'demo', is_active = true "
                    "WHERE id = :uid"
                ),
                {"hash": hash_password(demo_password), "uid": demo_id},
            )

    # Owner login comes strictly from OWNER_PASSWORD.
    owner_password = os.getenv("OWNER_PASSWORD") or ""
    if owner_password:
        bind.execute(
            sa.text("UPDATE users SET password_hash = :hash WHERE id = :id"),
            {"hash": hash_password(owner_password), "id": owner_id},
        )

    # 4. Enforce NOT NULL ownership, unique calendar IDs, and per-user constraints.
    for table in ("profile", "opportunity", "document", "action", "run_log", "email_log", "processed_email"):
        op.alter_column(table, "user_id", existing_type=sa.String(length=36), nullable=False)

    op.create_unique_constraint("uq_profile_user_id", "profile", ["user_id"])
    op.create_unique_constraint("uq_profile_calendar_id", "profile", ["calendar_id"])

    for table in ("action", "run_log", "email_log", "processed_email"):
        op.create_foreign_key(
            f"fk_{table}_user_id", table, "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])

    op.drop_constraint("uq_email_log_opp_offset_deadline", "email_log", type_="unique")
    op.create_unique_constraint(
        "uq_email_log_user_opp_offset_deadline",
        "email_log",
        ["user_id", "opportunity_id", "reminder_days", "deadline_date"],
    )
    op.drop_constraint("uq_processed_email_message_id", "processed_email", type_="unique")
    op.create_unique_constraint(
        "uq_processed_email_user_message_id", "processed_email", ["user_id", "message_id"]
    )

    op.drop_constraint("groq_usage_pkey", "groq_usage", type_="primary")
    op.create_primary_key("pk_groq_usage", "groq_usage", ["usage_date", "user_id"])


def downgrade() -> None:
    op.drop_constraint("pk_groq_usage", "groq_usage", type_="primary")
    op.create_primary_key("groq_usage_pkey", "groq_usage", ["usage_date"])

    op.drop_constraint("uq_processed_email_user_message_id", "processed_email", type_="unique")
    op.create_unique_constraint("uq_processed_email_message_id", "processed_email", ["message_id"])
    op.drop_constraint(
        "uq_email_log_user_opp_offset_deadline", "email_log", type_="unique"
    )
    op.create_unique_constraint(
        "uq_email_log_opp_offset_deadline",
        "email_log",
        ["opportunity_id", "reminder_days", "deadline_date"],
    )

    for table in ("action", "run_log", "email_log", "processed_email"):
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.drop_constraint(f"fk_{table}_user_id", table, type_="foreignkey")

    op.drop_constraint("uq_profile_calendar_id", "profile", type_="unique")
    op.drop_constraint("uq_profile_user_id", "profile", type_="unique")
    op.drop_constraint("ck_users_role", "users", type_="check")

    op.drop_column("groq_usage", "user_id")
    for table in ("action", "run_log", "email_log", "processed_email"):
        op.drop_column(table, "user_id")
    op.drop_column("profile", "email_verified")
    op.drop_column("profile", "calendar_id")
    op.drop_column("users", "session_valid_from")
    op.drop_column("users", "is_active")
    op.drop_column("users", "role")
