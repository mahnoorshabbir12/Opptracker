"""Email reminders opt-in columns on profile and email_log table.

Revision ID: 0003_email_reminders
Revises: 0002_search_now_and_quotas
Create Date: 2026-12-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_email_reminders"
down_revision: Union[str, None] = "0002_search_now_and_quotas"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "profile",
        sa.Column("email_reminders_enabled", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "profile",
        sa.Column("reminder_email", sa.String(length=320), nullable=True),
    )

    op.create_table(
        "email_log",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "opportunity_id",
            sa.String(length=36),
            sa.ForeignKey("opportunity.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reminder_days", sa.Integer(), nullable=False),
        sa.Column("deadline_date", sa.Date(), nullable=False),
        sa.Column("recipient", sa.String(length=320), nullable=False),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="sending"),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "opportunity_id",
            "reminder_days",
            "deadline_date",
            name="uq_email_log_opp_offset_deadline",
        ),
        sa.CheckConstraint("reminder_days IN (7, 3, 1)", name="ck_email_log_reminder_days"),
        sa.CheckConstraint("status IN ('sending', 'sent', 'failed')", name="ck_email_log_status"),
    )
    op.create_index("ix_email_log_opportunity_id", "email_log", ["opportunity_id"])


def downgrade() -> None:
    op.drop_index("ix_email_log_opportunity_id", table_name="email_log")
    op.drop_table("email_log")
    op.drop_column("profile", "reminder_email")
    op.drop_column("profile", "email_reminders_enabled")
