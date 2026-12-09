"""Widen users.role column to support Customer role.

Revision ID: 0003_add_customer_role
Revises: 0002_add_gst_warehouse_fields
Create Date: 2026-12-08 12:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_add_customer_role"
down_revision: Union[str, None] = "0002_add_gst_warehouse_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "role",
            existing_type=sa.String(length=7),
            type_=sa.String(length=20),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "role",
            existing_type=sa.String(length=20),
            type_=sa.String(length=7),
            existing_nullable=False,
        )
