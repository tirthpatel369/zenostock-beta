"""Pydantic schemas for dashboard analytics and system configuration."""

from decimal import Decimal
from pydantic import BaseModel, Field


class MonthlyCashflowPoint(BaseModel):
    month: str
    sales_revenue: Decimal
    purchase_expenditure: Decimal


class CategoryDistributionPoint(BaseModel):
    category: str
    total_units: int
    cost_value: Decimal
    retail_value: Decimal


class LowStockItemSummary(BaseModel):
    id: int
    sku: str
    name: str
    category: str
    current_stock: int
    reorder_point: int
    primary_supplier_id: int | None
    primary_supplier_name: str | None


class DashboardAnalyticsOut(BaseModel):
    total_cost_value: Decimal
    total_retail_value: Decimal
    total_active_skus: int
    low_stock_count: int
    monthly_turnover_rate: float
    open_receipts_count: int = 0
    orders_to_pack_count: int = 0
    committed_units: int = 0
    todays_transfers: int = 0
    timeframe: str = "6M"
    monthly_sales_vs_expenditure: list[MonthlyCashflowPoint]
    stock_by_category: list[CategoryDistributionPoint]
    low_stock_items: list[LowStockItemSummary]


class SystemSettingUpdate(BaseModel):
    key: str = Field(..., min_length=2, max_length=100, pattern=r"^[a-zA-Z0-9_.-]+$")
    value: str = Field(..., min_length=1, max_length=500)
    description: str = Field(default="", max_length=255)
