"""Add persistent favorites, application stages, and personal notes.

Revision ID: 0008_application_tracker
Revises: 0007_multi_user_isolation
Create Date: 2026-12-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008_application_tracker"
down_revision: Union[str, None] = "0007_multi_user_isolation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "opportunity",
        sa.Column("is_favorite", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "opportunity",
        sa.Column(
            "application_stage",
            sa.String(length=24),
            nullable=False,
            server_default="not_started",
        ),
    )
    op.add_column(
        "opportunity",
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("opportunity", "notes")
    op.drop_column("opportunity", "application_stage")
    op.drop_column("opportunity", "is_favorite")
