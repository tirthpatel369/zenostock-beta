"""Add GST, HSN/SAC, sub-category, batch, and warehouse bin columns to products.

Revision ID: 0002_add_gst_warehouse_fields
Revises: 0001_initial_schema
Create Date: 2026-12-08 00:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_add_gst_warehouse_fields"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column("sub_category", sa.String(length=100), nullable=False, server_default="Finished Goods"),
    )
    op.add_column(
        "products",
        sa.Column("hsn_code", sa.String(length=32), nullable=False, server_default="84710000"),
    )
    op.add_column(
        "products",
        sa.Column("gst_rate", sa.Numeric(precision=5, scale=2), nullable=False, server_default="18.00"),
    )
    op.add_column(
        "products",
        sa.Column("batch_number", sa.String(length=64), nullable=False, server_default="BATCH-2026-01"),
    )
    op.add_column(
        "products",
        sa.Column("warehouse_bin", sa.String(length=80), nullable=False, server_default="WH-AMD-A1"),
    )
    op.create_index("ix_products_sub_category", "products", ["sub_category"], unique=False)
    op.create_index("ix_products_warehouse_bin", "products", ["warehouse_bin"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_products_warehouse_bin", table_name="products")
    op.drop_index("ix_products_sub_category", table_name="products")
    op.drop_column("products", "warehouse_bin")
    op.drop_column("products", "batch_number")
    op.drop_column("products", "gst_rate")
    op.drop_column("products", "hsn_code")
    op.drop_column("products", "sub_category")
