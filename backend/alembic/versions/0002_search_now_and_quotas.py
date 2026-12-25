"""Search now columns on run_log and persistent groq_usage table.

Revision ID: 0002_search_now_and_quotas
Revises: 0001_initial_schema
Create Date: 2026-12-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_search_now_and_quotas"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "run_log",
        sa.Column("trigger", sa.String(length=16), nullable=False, server_default="scheduled"),
    )
    op.add_column(
        "run_log",
        sa.Column("status", sa.String(length=24), nullable=False, server_default="running"),
    )
    op.add_column(
        "run_log",
        sa.Column("searches_used", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_run_log_trigger", "run_log", ["trigger"])

    op.create_table(
        "groq_usage",
        sa.Column("usage_date", sa.Date(), primary_key=True),
        sa.Column("tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("groq_usage")
    op.drop_index("ix_run_log_trigger", table_name="run_log")
    op.drop_column("run_log", "searches_used")
    op.drop_column("run_log", "status")
    op.drop_column("run_log", "trigger")
