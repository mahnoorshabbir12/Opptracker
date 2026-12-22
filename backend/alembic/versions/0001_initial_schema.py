"""Initial OppTracker schema (profile, opportunity, action, run_log).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "profile",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("degree", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("semester", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("cgpa", sa.Float(), nullable=True),
        sa.Column("nationality", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("skills", json_type, nullable=False),
        sa.Column("interests", json_type, nullable=False),
        sa.Column("target_countries", json_type, nullable=False),
        sa.Column("documents_ready", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "opportunity",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("type", sa.String(length=80), nullable=False, server_default="other"),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("eligibility", json_type, nullable=False),
        sa.Column("required_docs", json_type, nullable=False),
        sa.Column("fit", sa.Float(), nullable=True),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="new"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("url", name="uq_opportunity_url"),
        sa.CheckConstraint(
            "status IN ('new', 'needs_review', 'accepted', 'skipped', 'closed')",
            name="ck_opportunity_status",
        ),
    )
    op.create_index("ix_opportunity_deadline", "opportunity", ["deadline"])
    op.create_index("ix_opportunity_score", "opportunity", ["score"])
    op.create_index("ix_opportunity_status", "opportunity", ["status"])

    op.create_table(
        "action",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "opportunity_id",
            sa.String(length=36),
            sa.ForeignKey("opportunity.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("proposed_events", json_type, nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("state", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("thread_id", sa.String(length=128), nullable=True),
        sa.Column("calendar_event_ids", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_action_opportunity_id", "action", ["opportunity_id"])
    op.create_index("ix_action_state", "action", ["state"])
    op.create_index("ix_action_thread_id", "action", ["thread_id"])

    op.create_table(
        "run_log",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("added", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_run_log_started_at", "run_log", ["started_at"])


def downgrade() -> None:
    op.drop_index("ix_run_log_started_at", table_name="run_log")
    op.drop_table("run_log")

    op.drop_index("ix_action_thread_id", table_name="action")
    op.drop_index("ix_action_state", table_name="action")
    op.drop_index("ix_action_opportunity_id", table_name="action")
    op.drop_table("action")

    op.drop_index("ix_opportunity_status", table_name="opportunity")
    op.drop_index("ix_opportunity_score", table_name="opportunity")
    op.drop_index("ix_opportunity_deadline", table_name="opportunity")
    op.drop_table("opportunity")

    op.drop_table("profile")
