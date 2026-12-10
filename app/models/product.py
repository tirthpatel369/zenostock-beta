"""Product catalog and immutable stock movement ledger ORM models."""

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utc_now


class MovementType(str, enum.Enum):
    INBOUND = "Inbound"
    OUTBOUND = "Outbound"
    ADJUSTMENT = "Adjustment"
    DAMAGE = "Damage"
    RETURN = "Return"


class Product(Base):
    """Inventory catalog item with GST, batch/bin tracking, pricing, and suppliers."""

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    sub_category: Mapped[str] = mapped_column(String(100), nullable=False, default="Finished Goods", index=True)
    hsn_code: Mapped[str] = mapped_column(String(32), nullable=False, default="84710000")
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("18.00"))
    batch_number: Mapped[str] = mapped_column(String(64), nullable=False, default="BATCH-2026-01")
    warehouse_bin: Mapped[str] = mapped_column(String(80), nullable=False, default="WH-AMD-A1", index=True)
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False, default=Decimal("1.00"))
    storage_requirement: Mapped[str] = mapped_column(String(64), nullable=False, default="Standard Shelf", index=True)

    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    cost_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reorder_point: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    current_stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    primary_supplier_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    secondary_supplier_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    organization_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    primary_supplier = relationship(
        "Supplier",
        foreign_keys=[primary_supplier_id],
        back_populates="primary_products",
    )
    secondary_supplier = relationship(
        "Supplier",
        foreign_keys=[secondary_supplier_id],
        back_populates="secondary_products",
    )
    stock_movements = relationship(
        "StockMovement",
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="desc(StockMovement.created_at)",
    )

    __table_args__ = (
        CheckConstraint("current_stock >= 0", name="non_negative_stock"),
        CheckConstraint("reorder_point >= 0", name="non_negative_reorder_point"),
        CheckConstraint("unit_price >= 0", name="non_negative_unit_price"),
        CheckConstraint("cost_price >= 0", name="non_negative_cost_price"),
        CheckConstraint("gst_rate >= 0", name="non_negative_gst_rate"),
        Index("ix_products_active_category", "is_active", "category"),
    )

    @property
    def is_low_stock(self) -> bool:
        return self.is_active and self.current_stock <= self.reorder_point

    @property
    def stock_status(self) -> str:
        if self.current_stock == 0:
            return "Out of Stock"
        if self.current_stock <= self.reorder_point:
            return "Low Stock"
        return "In Stock"


class StockMovement(Base):
    """Ledger entry recording every addition, subtraction, or allocation of stock."""

    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    movement_type: Mapped[MovementType] = mapped_column(
        SAEnum(MovementType, name="movement_type_enum", native_enum=False),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_before: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_after: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reference_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    product = relationship("Product", back_populates="stock_movements")
    user = relationship("User", back_populates="stock_movements")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="positive_movement_quantity"),
        CheckConstraint("stock_after >= 0", name="non_negative_stock_after"),
        Index("ix_stock_movements_product_ts", "product_id", "created_at"),
    )
