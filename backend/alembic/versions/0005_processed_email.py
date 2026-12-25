"""Processed forwarded emails table for IMAP deduplication.

Revision ID: 0005_processed_email
Revises: 0004_documents
Create Date: 2026-12-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_processed_email"
down_revision: Union[str, None] = "0004_documents"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "processed_email",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("message_id", sa.String(length=512), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("sender", sa.String(length=320), nullable=False, server_default=""),
        sa.Column("outcome", sa.String(length=32), nullable=False, server_default="added"),
        sa.Column(
            "opportunity_id",
            sa.String(length=36),
            sa.ForeignKey("opportunity.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("message_id", name="uq_processed_email_message_id"),
    )
    op.create_index("ix_processed_email_opportunity_id", "processed_email", ["opportunity_id"])


def downgrade() -> None:
    op.drop_index("ix_processed_email_opportunity_id", table_name="processed_email")
    op.drop_table("processed_email")
