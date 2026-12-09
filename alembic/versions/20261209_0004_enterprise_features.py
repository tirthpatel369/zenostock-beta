"""Add enterprise organizations, RBAC security fields, multi-warehouse stock, transfers, and support tickets.

Revision ID: 0004_enterprise_features
Revises: 0003_add_customer_role
Create Date: 2026-12-09 12:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_enterprise_features"
down_revision: Union[str, None] = "0003_add_customer_role"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("plan_tier", sa.String(length=32), nullable=False, server_default="Enterprise"),
        sa.Column("subscription_status", sa.String(length=32), nullable=False, server_default="Active"),
        sa.Column("max_users", sa.Integer(), nullable=False, server_default="50"),
        sa.Column("max_skus", sa.Integer(), nullable=False, server_default="5000"),
        sa.Column("gstin", sa.String(length=32), nullable=False, server_default="24AABCU9603R1ZM"),
        sa.Column("state_code", sa.String(length=8), nullable=False, server_default="24"),
        sa.Column("contact_email", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    op.create_index("ix_organizations_slug", "organizations", ["slug"], unique=True)
    op.create_index("ix_organizations_created_at", "organizations", ["created_at"], unique=False)

    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "role",
            existing_type=sa.String(length=20),
            type_=sa.String(length=30),
            existing_nullable=False,
        )
        batch_op.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("failed_login_attempts", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("totp_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("totp_secret", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("permissions_json", sa.Text(), nullable=False, server_default="{}"))
        batch_op.add_column(sa.Column("last_login_ip", sa.String(length=45), nullable=True))
        batch_op.create_foreign_key(
            "fk_users_organization_id", "organizations", ["organization_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_users_organization_id", ["organization_id"], unique=False)

    with op.batch_alter_table("suppliers") as batch_op:
        batch_op.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_suppliers_organization_id", "organizations", ["organization_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_suppliers_organization_id", ["organization_id"], unique=False)

    with op.batch_alter_table("products") as batch_op:
        batch_op.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_products_organization_id", "organizations", ["organization_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_products_organization_id", ["organization_id"], unique=False)

    op.create_table(
        "warehouses",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=140), nullable=False),
        sa.Column("city", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("address", sa.Text(), nullable=False, server_default=""),
        sa.Column("manager_id", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["manager_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_index("ix_warehouses_code", "warehouses", ["code"], unique=True)
    op.create_index("ix_warehouses_organization_id", "warehouses", ["organization_id"], unique=False)
    op.create_index("ix_warehouses_manager_id", "warehouses", ["manager_id"], unique=False)
    op.create_index("ix_warehouses_is_active", "warehouses", ["is_active"], unique=False)

    op.create_table(
        "warehouse_stocks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("warehouse_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bin_location", sa.String(length=64), nullable=False, server_default="A1-01"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity >= 0", name="non_negative_warehouse_stock"),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("warehouse_id", "product_id", name="uq_warehouse_product"),
    )
    op.create_index("ix_warehouse_stocks_warehouse_id", "warehouse_stocks", ["warehouse_id"], unique=False)
    op.create_index("ix_warehouse_stocks_product_id", "warehouse_stocks", ["product_id"], unique=False)

    op.create_table(
        "stock_transfers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("transfer_number", sa.String(length=40), nullable=False),
        sa.Column("from_warehouse_id", sa.Integer(), nullable=False),
        sa.Column("to_warehouse_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="Pending"),
        sa.Column("requested_by_id", sa.Integer(), nullable=True),
        sa.Column("approved_by_id", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("quantity > 0", name="positive_transfer_qty"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["from_warehouse_id"], ["warehouses.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["to_warehouse_id"], ["warehouses.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requested_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transfer_number"),
    )
    op.create_index("ix_stock_transfers_transfer_number", "stock_transfers", ["transfer_number"], unique=True)
    op.create_index("ix_stock_transfers_organization_id", "stock_transfers", ["organization_id"], unique=False)
    op.create_index("ix_stock_transfers_status", "stock_transfers", ["status"], unique=False)
    op.create_index("ix_stock_transfers_created_at", "stock_transfers", ["created_at"], unique=False)
    op.create_index("ix_stock_transfers_status_created", "stock_transfers", ["status", "created_at"], unique=False)

    op.create_table(
        "support_tickets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ticket_number", sa.String(length=40), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=60), nullable=False, server_default="General"),
        sa.Column("priority", sa.String(length=24), nullable=False, server_default="Normal"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="Open"),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("resolution_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ticket_number"),
    )
    op.create_index("ix_support_tickets_ticket_number", "support_tickets", ["ticket_number"], unique=True)
    op.create_index("ix_support_tickets_status", "support_tickets", ["status"], unique=False)
    op.create_index("ix_support_tickets_created_at", "support_tickets", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_table("support_tickets")
    op.drop_table("stock_transfers")
    op.drop_table("warehouse_stocks")
    op.drop_table("warehouses")

    with op.batch_alter_table("products") as batch_op:
        batch_op.drop_index("ix_products_organization_id")
        batch_op.drop_constraint("fk_products_organization_id", type_="foreignkey")
        batch_op.drop_column("organization_id")

    with op.batch_alter_table("suppliers") as batch_op:
        batch_op.drop_index("ix_suppliers_organization_id")
        batch_op.drop_constraint("fk_suppliers_organization_id", type_="foreignkey")
        batch_op.drop_column("organization_id")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index("ix_users_organization_id")
        batch_op.drop_constraint("fk_users_organization_id", type_="foreignkey")
        batch_op.drop_column("last_login_ip")
        batch_op.drop_column("permissions_json")
        batch_op.drop_column("totp_secret")
        batch_op.drop_column("totp_enabled")
        batch_op.drop_column("locked_until")
        batch_op.drop_column("failed_login_attempts")
        batch_op.drop_column("organization_id")
        batch_op.alter_column(
            "role",
            existing_type=sa.String(length=30),
            type_=sa.String(length=20),
            existing_nullable=False,
        )

    op.drop_table("organizations")
