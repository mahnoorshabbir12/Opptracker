"""Uploaded student PDF documents table.

Revision ID: 0004_documents
Revises: 0003_email_reminders
Create Date: 2026-12-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_documents"
down_revision: Union[str, None] = "0003_email_reminders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "document",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("doc_type", sa.String(length=64), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False, server_default="application/pdf"),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("issued_date", sa.Date(), nullable=True),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("is_readable", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("read_error", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("size_bytes >= 0 AND size_bytes <= 2097152", name="ck_document_size_limit"),
    )
    op.create_index("ix_document_doc_type", "document", ["doc_type"])


def downgrade() -> None:
    op.drop_index("ix_document_doc_type", table_name="document")
    op.drop_table("document")
