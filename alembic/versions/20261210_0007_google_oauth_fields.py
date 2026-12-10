"""Add auth_provider and google_sub columns to users table for Google OAuth 2.0 / OIDC.

Revision ID: 0007_google_oauth_fields
Revises: 0006_user_avatar_url
Create Date: 2026-12-10 16:15:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_google_oauth_fields"
down_revision: Union[str, None] = "0006_user_avatar_url"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = {c["name"] for c in inspector.get_columns("users")}
    existing_idxs = {i["name"] for i in inspector.get_indexes("users")}

    if "auth_provider" not in existing_cols:
        op.add_column(
            "users",
            sa.Column("auth_provider", sa.String(length=32), nullable=False, server_default="local"),
        )
    if "google_sub" not in existing_cols:
        op.add_column(
            "users",
            sa.Column("google_sub", sa.String(length=128), nullable=True),
        )
    if "ix_users_google_sub" not in existing_idxs:
        op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_google_sub", table_name="users")
    op.drop_column("users", "google_sub")
    op.drop_column("users", "auth_provider")
