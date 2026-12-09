"""Supplier / vendor ORM model."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utc_now


class Supplier(Base):
    """Vendor profile linked to primary and secondary product sourcing."""

    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vendor_name: Mapped[str] = mapped_column(String(150), unique=True, nullable=False, index=True)
    contact_person: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    phone: Mapped[str] = mapped_column(String(40), nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payment_terms: Mapped[str] = mapped_column(String(100), nullable=False, default="Net 30")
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

    primary_products = relationship(
        "Product",
        foreign_keys="Product.primary_supplier_id",
        back_populates="primary_supplier",
    )
    secondary_products = relationship(
        "Product",
        foreign_keys="Product.secondary_supplier_id",
        back_populates="secondary_supplier",
    )
    purchase_orders = relationship("PurchaseOrder", back_populates="supplier")
