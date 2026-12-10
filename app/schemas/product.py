"""Pydantic schemas for products and stock movements."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.product import MovementType


class ProductCreate(BaseModel):
    sku: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    name: str = Field(..., min_length=2, max_length=180)
    description: str = Field(default="", max_length=2000)
    category: str = Field(..., min_length=2, max_length=100)
    sub_category: str = Field(default="Finished Goods", min_length=2, max_length=100)
    hsn_code: str = Field(default="84710000", min_length=2, max_length=32)
    gst_rate: Decimal = Field(default=Decimal("18.00"), ge=Decimal("0.00"), le=Decimal("28.00"), decimal_places=2)
    batch_number: str = Field(default="BATCH-2026-01", min_length=2, max_length=64)
    warehouse_bin: str = Field(default="WH-AMD-A1", min_length=2, max_length=80)
    weight_kg: Decimal = Field(default=Decimal("1.00"), ge=Decimal("0.00"), decimal_places=2)
    storage_requirement: str = Field(default="Standard Shelf", min_length=2, max_length=64)
    unit_price: Decimal = Field(..., ge=Decimal("0.00"), decimal_places=2)
    cost_price: Decimal = Field(..., ge=Decimal("0.00"), decimal_places=2)
    reorder_point: int = Field(default=10, ge=0)
    current_stock: int = Field(default=0, ge=0)
    primary_supplier_id: int | None = Field(default=None, gt=0)
    secondary_supplier_id: int | None = Field(default=None, gt=0)
    is_active: bool = True

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().upper()
        return cleaned or None

    @model_validator(mode="after")
    def validate_suppliers(self) -> "ProductCreate":
        if (
            self.primary_supplier_id is not None
            and self.secondary_supplier_id is not None
            and self.primary_supplier_id == self.secondary_supplier_id
        ):
            raise ValueError("Primary and secondary suppliers must be different.")
        return self


class ProductUpdate(BaseModel):
    sku: str | None = Field(default=None, min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str | None = Field(default=None, min_length=2, max_length=180)
    description: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, min_length=2, max_length=100)
    sub_category: str | None = Field(default=None, min_length=2, max_length=100)
    hsn_code: str | None = Field(default=None, min_length=2, max_length=32)
    gst_rate: Decimal | None = Field(default=None, ge=Decimal("0.00"), le=Decimal("28.00"), decimal_places=2)
    batch_number: str | None = Field(default=None, min_length=2, max_length=64)
    warehouse_bin: str | None = Field(default=None, min_length=2, max_length=80)
    weight_kg: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)
    storage_requirement: str | None = Field(default=None, min_length=2, max_length=64)
    unit_price: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)
    cost_price: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)
    reorder_point: int | None = Field(default=None, ge=0)
    primary_supplier_id: int | None = Field(default=None, gt=0)
    secondary_supplier_id: int | None = Field(default=None, gt=0)
    is_active: bool | None = None

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, v: str | None) -> str | None:
        return v.strip().upper() if v is not None else None


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sku: str
    name: str
    description: str
    category: str
    sub_category: str
    hsn_code: str
    gst_rate: Decimal
    batch_number: str
    warehouse_bin: str
    weight_kg: Decimal = Decimal("1.00")
    storage_requirement: str = "Standard Shelf"
    unit_price: Decimal
    cost_price: Decimal
    reorder_point: int
    current_stock: int
    primary_supplier_id: int | None
    secondary_supplier_id: int | None
    is_active: bool
    is_low_stock: bool
    stock_status: str
    created_at: datetime
    updated_at: datetime


class StockAdjustmentRequest(BaseModel):
    movement_type: MovementType
    quantity: int = Field(..., gt=0, le=1_000_000)
    direction: Literal["add", "subtract"] | None = None
    reason: str = Field(..., min_length=3, max_length=255)

    @model_validator(mode="after")
    def validate_direction(self) -> "StockAdjustmentRequest":
        if self.movement_type == MovementType.ADJUSTMENT and self.direction is None:
            raise ValueError("Direction ('add' or 'subtract') is required for Adjustment movements.")
        return self


class StockMovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    user_id: int | None
    movement_type: MovementType
    quantity: int
    quantity_delta: int
    stock_before: int
    stock_after: int
    reason: str
    reference_type: str | None
    reference_id: int | None
    created_at: datetime
