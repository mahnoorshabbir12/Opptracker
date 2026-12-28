"""Track preparation time and source refresh timestamps.

Revision ID: 0009_prep_tracking_source_refresh
Revises: 0008_application_tracker
Create Date: 2026-12-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_prep_tracking_source_refresh"
down_revision: Union[str, None] = "0008_application_tracker"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "opportunity",
        sa.Column("preparation_seconds", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "opportunity",
        sa.Column("source_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "opportunity",
        sa.Column("preparation_started_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("opportunity", "preparation_started_at")
    op.drop_column("opportunity", "source_checked_at")
    op.drop_column("opportunity", "preparation_seconds")
