"""Add avatar_url profile picture support to users table.

Revision ID: 0006_user_avatar_url
Revises: 0005_catalog_zones_auth_flows
Create Date: 2026-12-10 14:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_user_avatar_url"
down_revision: Union[str, None] = "0005_catalog_zones_auth_flows"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("avatar_url", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("users", "avatar_url")
