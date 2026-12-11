"""Admin system configuration, audit log querying, and database backup service."""

from datetime import datetime, timezone
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging_config import get_logger
from app.models.order import PurchaseOrder, SalesOrder
from app.models.product import Product, StockMovement
from app.models.settings import SystemSetting
from app.models.supplier import Supplier
from app.models.user import AuditLog, User
from app.schemas.dashboard import SystemSettingUpdate
from app.services.auth_service import record_audit_log

logger = get_logger(__name__)

_SETTINGS_CACHE: dict[str, str] | None = None
_SETTINGS_CACHE_TS: float = 0.0
_SETTINGS_TTL_SECONDS = 30.0


def invalidate_settings_cache() -> None:
    global _SETTINGS_CACHE, _SETTINGS_CACHE_TS
    _SETTINGS_CACHE = None
    _SETTINGS_CACHE_TS = 0.0


def list_settings(db: Session) -> list[SystemSetting]:
    return list(db.scalars(select(SystemSetting).order_by(SystemSetting.key.asc())).all())


def get_settings_map(db: Session) -> dict[str, str]:
    global _SETTINGS_CACHE, _SETTINGS_CACHE_TS
    bind = db.get_bind()
    is_sqlite = bind is not None and str(bind.url).startswith("sqlite")
    if not is_sqlite and _SETTINGS_CACHE is not None and (time.monotonic() - _SETTINGS_CACHE_TS) < _SETTINGS_TTL_SECONDS:
        return dict(_SETTINGS_CACHE)
    data = {s.key: s.value for s in list_settings(db)}
    if not is_sqlite:
        _SETTINGS_CACHE = dict(data)
        _SETTINGS_CACHE_TS = time.monotonic()
    return data


def upsert_setting(
    db: Session,
    payload: SystemSettingUpdate,
    actor: User,
    ip_address: str | None = None,
) -> SystemSetting:
    try:
        setting = db.scalar(select(SystemSetting).where(SystemSetting.key == payload.key))
        if setting is None:
            setting = SystemSetting(
                key=payload.key,
                value=payload.value,
                description=payload.description,
            )
            db.add(setting)
        else:
            setting.value = payload.value
            if payload.description:
                setting.description = payload.description

        record_audit_log(
            db,
            action="SETTING_UPDATED",
            resource_type="system_setting",
            resource_id=payload.key,
            details=f"Set '{payload.key}' = '{payload.value}'",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(setting)
        invalidate_settings_cache()
        return setting
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to upsert system setting")
        raise RuntimeError("Database error updating system setting.") from exc


def list_audit_logs(db: Session, limit: int = 200) -> list[AuditLog]:
    return list(
        db.scalars(
            select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
        ).all()
    )


def export_database_backup(
    db: Session,
    actor: User,
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Generate a portable JSON backup snapshot of all IMS tables (excluding password hashes)."""
    try:
        users = [
            {
                "id": u.id,
                "username": u.username,
                "email": u.email,
                "full_name": u.full_name,
                "role": u.role.value,
                "is_active": u.is_active,
                "created_at": u.created_at.isoformat(),
            }
            for u in db.scalars(select(User).order_by(User.id)).all()
        ]
        suppliers = [
            {
                "id": s.id,
                "vendor_name": s.vendor_name,
                "contact_person": s.contact_person,
                "email": s.email,
                "phone": s.phone,
                "address": s.address,
                "payment_terms": s.payment_terms,
                "is_active": s.is_active,
            }
            for s in db.scalars(select(Supplier).order_by(Supplier.id)).all()
        ]
        products = [
            {
                "id": p.id,
                "sku": p.sku,
                "name": p.name,
                "category": p.category,
                "unit_price": str(p.unit_price),
                "cost_price": str(p.cost_price),
                "reorder_point": p.reorder_point,
                "current_stock": p.current_stock,
                "primary_supplier_id": p.primary_supplier_id,
                "secondary_supplier_id": p.secondary_supplier_id,
                "is_active": p.is_active,
            }
            for p in db.scalars(select(Product).order_by(Product.id)).all()
        ]
        movements = [
            {
                "id": m.id,
                "product_id": m.product_id,
                "user_id": m.user_id,
                "movement_type": m.movement_type.value,
                "quantity": m.quantity,
                "quantity_delta": m.quantity_delta,
                "stock_before": m.stock_before,
                "stock_after": m.stock_after,
                "reason": m.reason,
                "created_at": m.created_at.isoformat(),
            }
            for m in db.scalars(select(StockMovement).order_by(StockMovement.id)).all()
        ]
        purchase_orders = [
            {
                "id": po.id,
                "po_number": po.po_number,
                "supplier_id": po.supplier_id,
                "status": po.status.value,
                "total_amount": str(po.total_amount),
                "created_at": po.created_at.isoformat(),
            }
            for po in db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id)).all()
        ]
        sales_orders = [
            {
                "id": so.id,
                "so_number": so.so_number,
                "customer_name": so.customer_name,
                "status": so.status.value,
                "total_amount": str(so.total_amount),
                "created_at": so.created_at.isoformat(),
            }
            for so in db.scalars(select(SalesOrder).order_by(SalesOrder.id)).all()
        ]
        settings = [
            {"key": s.key, "value": s.value, "description": s.description}
            for s in db.scalars(select(SystemSetting).order_by(SystemSetting.id)).all()
        ]

        record_audit_log(
            db,
            action="DATABASE_BACKUP_EXPORTED",
            resource_type="system",
            details="Exported full IMS JSON database backup snapshot",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()

        return {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "exported_by": actor.username,
            "counts": {
                "users": len(users),
                "suppliers": len(suppliers),
                "products": len(products),
                "stock_movements": len(movements),
                "purchase_orders": len(purchase_orders),
                "sales_orders": len(sales_orders),
                "system_settings": len(settings),
            },
            "data": {
                "users": users,
                "suppliers": suppliers,
                "products": products,
                "stock_movements": movements,
                "purchase_orders": purchase_orders,
                "sales_orders": sales_orders,
                "system_settings": settings,
            },
        }
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to export database backup")
        raise RuntimeError("Database error exporting backup.") from exc
