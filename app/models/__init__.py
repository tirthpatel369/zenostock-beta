"""Export all ORM models so Alembic autogenerate and metadata.create_all discover them."""

from app.models.order import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    SalesOrder,
    SalesOrderItem,
    SalesOrderStatus,
)
from app.models.product import MovementType, Product, StockMovement
from app.models.settings import SystemSetting
from app.models.supplier import Supplier
from app.models.user import AuditLog, User, UserRole

__all__ = [
    "AuditLog",
    "MovementType",
    "Product",
    "PurchaseOrder",
    "PurchaseOrderItem",
    "PurchaseOrderStatus",
    "SalesOrder",
    "SalesOrderItem",
    "SalesOrderStatus",
    "StockMovement",
    "Supplier",
    "SystemSetting",
    "User",
    "UserRole",
]
