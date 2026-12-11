"""Inventory catalog and atomic stock movement services."""

import re
import secrets
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import (
    ConflictError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from app.core.logging_config import get_logger
from app.models.enterprise import Organization
from app.models.order import PurchaseOrderItem, SalesOrderItem
from app.models.product import MovementType, Product, StockMovement
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.schemas.product import ProductCreate, ProductUpdate, StockAdjustmentRequest
from app.services.auth_service import record_audit_log

logger = get_logger(__name__)


def _generate_sku(db: Session, category: str) -> str:
    prefix = re.sub(r"[^A-Z0-9]", "", category.upper())[:3] or "GEN"
    for _ in range(10):
        candidate = f"SKU-{prefix}-{secrets.token_hex(3).upper()}"
        exists = db.scalar(select(Product.id).where(Product.sku == candidate))
        if exists is None:
            return candidate
    return f"SKU-{prefix}-{secrets.token_hex(5).upper()}"


def _validate_supplier_ids(
    db: Session,
    primary_id: int | None,
    secondary_id: int | None,
) -> None:
    if primary_id is not None and secondary_id is not None and primary_id == secondary_id:
        raise ValidationError("Primary and secondary suppliers must be different.")
    for sid in (primary_id, secondary_id):
        if sid is not None and db.get(Supplier, sid) is None:
            raise NotFoundError(f"Supplier #{sid} not found.")


def list_products(
    db: Session,
    *,
    search: str | None = None,
    category: str | None = None,
    low_stock_only: bool = False,
    include_inactive: bool = False,
    organization_id: int | None = None,
) -> list[Product]:
    stmt = (
        select(Product)
        .options(joinedload(Product.primary_supplier), joinedload(Product.secondary_supplier))
        .order_by(Product.id.desc())
    )
    if organization_id is not None:
        stmt = stmt.where(Product.organization_id == organization_id)
    if not include_inactive:
        stmt = stmt.where(Product.is_active.is_(True))
    if category:
        stmt = stmt.where(Product.category == category)
    if low_stock_only:
        stmt = stmt.where(Product.current_stock <= Product.reorder_point)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(or_(Product.sku.ilike(term), Product.name.ilike(term), Product.category.ilike(term)))
    return list(db.scalars(stmt).all())


def get_product(db: Session, product_id: int, organization_id: int | None = None) -> Product:
    product = db.scalar(
        select(Product)
        .options(joinedload(Product.primary_supplier), joinedload(Product.secondary_supplier))
        .where(Product.id == product_id)
    )
    if product is None or (organization_id is not None and product.organization_id != organization_id):
        raise NotFoundError(f"Product #{product_id} not found.")
    return product


def create_product(
    db: Session,
    payload: ProductCreate,
    actor: User,
    ip_address: str | None = None,
) -> Product:
    _validate_supplier_ids(db, payload.primary_supplier_id, payload.secondary_supplier_id)
    if actor.organization_id is not None:
        org = db.get(Organization, actor.organization_id)
        if org is not None:
            current_count = db.scalar(
                select(func.count(Product.id)).where(Product.organization_id == org.id)
            ) or 0
            if current_count >= org.max_skus:
                raise ValidationError(
                    f"SKU limit ({org.max_skus}) reached for your {org.plan_tier} plan. Upgrade plan to add more SKUs."
                )

    sku = payload.sku or _generate_sku(db, payload.category)

    try:
        product = Product(
            sku=sku,
            name=payload.name.strip(),
            description=payload.description.strip(),
            category=payload.category.strip(),
            sub_category=payload.sub_category.strip(),
            hsn_code=payload.hsn_code.strip(),
            gst_rate=payload.gst_rate,
            batch_number=payload.batch_number.strip(),
            warehouse_bin=payload.warehouse_bin.strip(),
            weight_kg=payload.weight_kg,
            storage_requirement=payload.storage_requirement.strip(),
            unit_price=payload.unit_price,
            cost_price=payload.cost_price,
            reorder_point=payload.reorder_point,
            current_stock=payload.current_stock,
            primary_supplier_id=payload.primary_supplier_id,
            secondary_supplier_id=payload.secondary_supplier_id,
            organization_id=actor.organization_id,
            is_active=payload.is_active,
        )
        db.add(product)
        db.flush()

        if product.current_stock > 0:
            db.add(
                StockMovement(
                    product_id=product.id,
                    user_id=actor.id,
                    movement_type=MovementType.INBOUND,
                    quantity=product.current_stock,
                    quantity_delta=product.current_stock,
                    stock_before=0,
                    stock_after=product.current_stock,
                    reason="Initial opening stock balance",
                    reference_type="ProductInit",
                    reference_id=product.id,
                )
            )

        record_audit_log(
            db,
            action="PRODUCT_CREATED",
            resource_type="product",
            resource_id=product.id,
            details=f"Created SKU {product.sku} ({product.name}) with stock={product.current_stock}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        return get_product(db, product.id)
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"A product with SKU '{sku}' already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to create product")
        raise RuntimeError("Database error creating product.") from exc


def update_product(
    db: Session,
    product_id: int,
    payload: ProductUpdate,
    actor: User,
    ip_address: str | None = None,
) -> Product:
    org_scope = None if actor.role == UserRole.SUPER_ADMIN else actor.organization_id
    product = get_product(db, product_id, organization_id=org_scope)
    data = payload.model_dump(exclude_unset=True)

    new_primary = data.get("primary_supplier_id", product.primary_supplier_id)
    new_secondary = data.get("secondary_supplier_id", product.secondary_supplier_id)
    _validate_supplier_ids(db, new_primary, new_secondary)

    try:
        for field, value in data.items():
            if isinstance(value, str):
                value = value.strip()
            setattr(product, field, value)

        record_audit_log(
            db,
            action="PRODUCT_UPDATED",
            resource_type="product",
            resource_id=product.id,
            details=f"Updated SKU {product.sku}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        return get_product(db, product.id)
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("SKU already exists on another product.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to update product")
        raise RuntimeError("Database error updating product.") from exc


def delete_product(
    db: Session,
    product_id: int,
    actor: User,
    ip_address: str | None = None,
) -> None:
    org_scope = None if actor.role == UserRole.SUPER_ADMIN else actor.organization_id
    product = get_product(db, product_id, organization_id=org_scope)
    in_po = db.scalar(select(PurchaseOrderItem.id).where(PurchaseOrderItem.product_id == product_id).limit(1))
    in_so = db.scalar(select(SalesOrderItem.id).where(SalesOrderItem.product_id == product_id).limit(1))
    if in_po is not None or in_so is not None:
        raise ConflictError(
            "Cannot delete product referenced by existing orders. Deactivate it instead."
        )

    try:
        sku = product.sku
        db.delete(product)
        record_audit_log(
            db,
            action="PRODUCT_DELETED",
            resource_type="product",
            resource_id=product_id,
            details=f"Deleted product SKU {sku}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to delete product")
        raise RuntimeError("Database error deleting product.") from exc


def apply_stock_change(
    db: Session,
    *,
    product: Product,
    movement_type: MovementType,
    quantity: int,
    delta: int,
    reason: str,
    actor: User,
    reference_type: str | None = None,
    reference_id: int | None = None,
) -> StockMovement:
    """Apply an atomic stock delta and create a StockMovement entry inside an active transaction."""
    before = product.current_stock
    after = before + delta
    if after < 0:
        raise InsufficientStockError(
            f"Insufficient stock for {product.sku} ({product.name}): "
            f"available={before}, requested deduction={abs(delta)}."
        )

    product.current_stock = after
    movement = StockMovement(
        product_id=product.id,
        user_id=actor.id,
        movement_type=movement_type,
        quantity=quantity,
        quantity_delta=delta,
        stock_before=before,
        stock_after=after,
        reason=reason.strip(),
        reference_type=reference_type,
        reference_id=reference_id,
    )
    db.add(movement)
    return movement


def adjust_stock(
    db: Session,
    product_id: int,
    payload: StockAdjustmentRequest,
    actor: User,
    ip_address: str | None = None,
) -> StockMovement:
    """Record a manual stock movement (Inbound, Outbound, Adjustment, Damage, Return)."""
    try:
        stmt = select(Product).where(Product.id == product_id).with_for_update()
        product = db.scalar(stmt)
        org_scope = None if actor.role == UserRole.SUPER_ADMIN else actor.organization_id
        if product is None or (org_scope is not None and product.organization_id != org_scope):
            raise NotFoundError(f"Product #{product_id} not found.")

        if payload.movement_type in (MovementType.INBOUND, MovementType.RETURN):
            delta = payload.quantity
        elif payload.movement_type in (MovementType.OUTBOUND, MovementType.DAMAGE):
            delta = -payload.quantity
        else:
            delta = payload.quantity if payload.direction == "add" else -payload.quantity

        movement = apply_stock_change(
            db,
            product=product,
            movement_type=payload.movement_type,
            quantity=payload.quantity,
            delta=delta,
            reason=payload.reason,
            actor=actor,
            reference_type="Manual",
            reference_id=product.id,
        )
        db.flush()

        record_audit_log(
            db,
            action="STOCK_MOVEMENT_RECORDED",
            resource_type="product",
            resource_id=product.id,
            details=(
                f"{payload.movement_type.value} ({delta:+d}) on {product.sku}: "
                f"{movement.stock_before} -> {movement.stock_after} | Reason: {payload.reason}"
            ),
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(movement)
        return movement
    except (NotFoundError, InsufficientStockError, ValidationError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to adjust stock")
        raise RuntimeError("Database error recording stock movement.") from exc


def list_stock_movements(
    db: Session,
    *,
    product_id: int | None = None,
    movement_type: MovementType | None = None,
    organization_id: int | None = None,
    limit: int = 150,
) -> list[StockMovement]:
    stmt = (
        select(StockMovement)
        .join(Product, StockMovement.product_id == Product.id)
        .options(joinedload(StockMovement.product), joinedload(StockMovement.user))
        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
        .limit(limit)
    )
    if organization_id is not None:
        stmt = stmt.where(Product.organization_id == organization_id)
    if product_id is not None:
        stmt = stmt.where(StockMovement.product_id == product_id)
    if movement_type is not None:
        stmt = stmt.where(StockMovement.movement_type == movement_type)
    return list(db.scalars(stmt).all())


def list_low_stock_products(db: Session, organization_id: int | None = None) -> list[Product]:
    return list_products(db, low_stock_only=True, include_inactive=False, organization_id=organization_id)


def list_low_stock_nav_summary(
    db: Session,
    organization_id: int | None = None,
    limit: int = 6,
) -> tuple[int, list[dict]]:
    """Lightweight low-stock count and header dropdown preview with zero unnecessary supplier joins."""
    stmt = (
        select(Product.id, Product.sku, Product.name, Product.current_stock, Product.reorder_point)
        .where(Product.is_active.is_(True), Product.current_stock <= Product.reorder_point)
        .order_by(Product.current_stock.asc(), Product.id.desc())
    )
    if organization_id is not None:
        stmt = stmt.where(Product.organization_id == organization_id)
    rows = db.execute(stmt).all()
    items = [
        {
            "id": r.id,
            "sku": r.sku,
            "name": r.name,
            "current_stock": r.current_stock,
            "reorder_point": r.reorder_point,
        }
        for r in rows[:limit]
    ]
    return len(rows), items


def list_categories(db: Session, organization_id: int | None = None) -> list[str]:
    stmt = select(Product.category).where(Product.is_active.is_(True))
    if organization_id is not None:
        stmt = stmt.where(Product.organization_id == organization_id)
    rows = db.scalars(stmt.distinct().order_by(Product.category.asc())).all()
    return list(rows)
