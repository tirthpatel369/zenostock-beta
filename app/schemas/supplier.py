"""Pydantic schemas for suppliers and vendors."""

from datetime import datetime
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class SupplierCreate(BaseModel):
    vendor_name: str = Field(..., min_length=2, max_length=150)
    contact_person: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    phone: str = Field(..., min_length=5, max_length=40)
    address: str = Field(default="", max_length=1000)
    payment_terms: str = Field(default="Net 30", min_length=2, max_length=100)
    is_active: bool = True


class SupplierUpdate(BaseModel):
    vendor_name: str | None = Field(default=None, min_length=2, max_length=150)
    contact_person: str | None = Field(default=None, min_length=2, max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, min_length=5, max_length=40)
    address: str | None = Field(default=None, max_length=1000)
    payment_terms: str | None = Field(default=None, min_length=2, max_length=100)
    is_active: bool | None = None


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    vendor_name: str
    contact_person: str
    email: str
    phone: str
    address: str
    payment_terms: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
