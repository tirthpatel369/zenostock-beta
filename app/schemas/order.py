"""Pydantic schemas for Purchase Orders and Sales Orders."""

from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.order import PurchaseOrderStatus, SalesOrderStatus


class PurchaseOrderItemCreate(BaseModel):
    product_id: int = Field(..., gt=0)
    quantity_ordered: int = Field(..., gt=0, le=1_000_000)
    unit_cost: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)


class PurchaseOrderCreate(BaseModel):
    supplier_id: int = Field(..., gt=0)
    notes: str = Field(default="", max_length=1000)
    items: list[PurchaseOrderItemCreate] = Field(..., min_length=1)

    @field_validator("items")
    @classmethod
    def ensure_unique_products(cls, items: list[PurchaseOrderItemCreate]) -> list[PurchaseOrderItemCreate]:
        pids = [item.product_id for item in items]
        if len(pids) != len(set(pids)):
            raise ValueError("Duplicate products are not allowed in the same Purchase Order.")
        return items


class PurchaseOrderPartialItem(BaseModel):
    product_id: int = Field(..., gt=0)
    quantity_received_now: int = Field(..., gt=0, le=1_000_000)


class PurchaseOrderStatusUpdate(BaseModel):
    status: PurchaseOrderStatus
    received_items: list[PurchaseOrderPartialItem] | None = None


class PurchaseOrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    quantity_ordered: int
    quantity_received: int
    unit_cost: Decimal


class PurchaseOrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    po_number: str
    supplier_id: int
    created_by_id: int | None
    approved_by_id: int | None
    status: PurchaseOrderStatus
    notes: str
    total_amount: Decimal
    ordered_at: datetime | None
    received_at: datetime | None
    created_at: datetime
    items: list[PurchaseOrderItemOut] = []


class SalesOrderItemCreate(BaseModel):
    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=1_000_000)
    unit_price: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)


class SalesOrderCreate(BaseModel):
    customer_name: str = Field(..., min_length=2, max_length=150)
    customer_email: EmailStr | None = None
    shipping_address: str = Field(default="", max_length=1000)
    notes: str = Field(default="", max_length=1000)
    items: list[SalesOrderItemCreate] = Field(..., min_length=1)

    @field_validator("items")
    @classmethod
    def ensure_unique_products(cls, items: list[SalesOrderItemCreate]) -> list[SalesOrderItemCreate]:
        pids = [item.product_id for item in items]
        if len(pids) != len(set(pids)):
            raise ValueError("Duplicate products are not allowed in the same Sales Order.")
        return items


class SalesOrderStatusUpdate(BaseModel):
    status: SalesOrderStatus


class SalesOrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    quantity: int
    unit_price: Decimal


class SalesOrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    so_number: str
    customer_name: str
    customer_email: str | None
    shipping_address: str
    created_by_id: int | None
    approved_by_id: int | None
    status: SalesOrderStatus
    notes: str
    total_amount: Decimal
    processed_at: datetime | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    created_at: datetime
    items: list[SalesOrderItemOut] = []
