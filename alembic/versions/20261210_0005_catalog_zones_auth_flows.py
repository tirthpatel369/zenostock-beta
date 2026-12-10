"""Add product weights/storage requirements, warehouse zones/capacities, and user verification/reset tokens.

Revision ID: 0005_catalog_zones_auth_flows
Revises: 0004_enterprise_features
Create Date: 2026-12-10 12:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_catalog_zones_auth_flows"
down_revision: Union[str, None] = "0004_enterprise_features"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column("weight_kg", sa.Numeric(precision=8, scale=2), nullable=False, server_default="1.00"),
    )
    op.add_column(
        "products",
        sa.Column("storage_requirement", sa.String(length=64), nullable=False, server_default="Standard Shelf"),
    )
    op.create_index("ix_products_storage_requirement", "products", ["storage_requirement"], unique=False)

    op.add_column(
        "warehouses",
        sa.Column("zone_type", sa.String(length=64), nullable=False, server_default="Standard Shelves"),
    )
    op.add_column(
        "warehouses",
        sa.Column("capacity_units", sa.Integer(), nullable=False, server_default="1000"),
    )

    op.add_column(
        "users",
        sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "users",
        sa.Column("verification_token", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("reset_token", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("reset_token_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "reset_token_expires_at")
    op.drop_column("users", "reset_token")
    op.drop_column("users", "verification_token")
    op.drop_column("users", "email_verified")

    op.drop_column("warehouses", "capacity_units")
    op.drop_column("warehouses", "zone_type")

    op.drop_index("ix_products_storage_requirement", table_name="products")
    op.drop_column("products", "storage_requirement")
    op.drop_column("products", "weight_kg")
