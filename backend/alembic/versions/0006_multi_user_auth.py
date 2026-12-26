"""Multi-user auth: users table and nullable user_id ownership columns.

Revision ID: 0006_multi_user_auth
Revises: 0005_processed_email
Create Date: 2026-12-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_multi_user_auth"
down_revision: Union[str, None] = "0005_processed_email"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index("ix_users_email", "users", ["email"])

    op.add_column("profile", sa.Column("user_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_profile_user_id", "profile", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index("ix_profile_user_id", "profile", ["user_id"])

    op.add_column("opportunity", sa.Column("user_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_opportunity_user_id", "opportunity", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index("ix_opportunity_user_id", "opportunity", ["user_id"])
    op.drop_constraint("uq_opportunity_url", "opportunity", type_="unique")
    op.create_unique_constraint("uq_opportunity_user_url", "opportunity", ["user_id", "url"])

    op.add_column("document", sa.Column("user_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_document_user_id", "document", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index("ix_document_user_id", "document", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_document_user_id", table_name="document")
    op.drop_constraint("fk_document_user_id", "document", type_="foreignkey")
    op.drop_column("document", "user_id")

    op.drop_constraint("uq_opportunity_user_url", "opportunity", type_="unique")
    op.create_unique_constraint("uq_opportunity_url", "opportunity", ["url"])
    op.drop_index("ix_opportunity_user_id", table_name="opportunity")
    op.drop_constraint("fk_opportunity_user_id", "opportunity", type_="foreignkey")
    op.drop_column("opportunity", "user_id")

    op.drop_index("ix_profile_user_id", table_name="profile")
    op.drop_constraint("fk_profile_user_id", "profile", type_="foreignkey")
    op.drop_column("profile", "user_id")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
