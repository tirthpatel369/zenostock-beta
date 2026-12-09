"""Purchase Order (Inbound) and Sales Order (Outbound) workflow services."""

import secrets
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import (
    InsufficientStockError,
    InvalidStateTransitionError,
    NotFoundError,
    ValidationError,
)
from app.core.logging_config import get_logger
from app.db.base import utc_now
from app.models.order import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    SalesOrder,
    SalesOrderItem,
    SalesOrderStatus,
)
from app.models.product import MovementType, Product
from app.models.supplier import Supplier
from app.models.user import User
from app.schemas.order import (
    PurchaseOrderCreate,
    PurchaseOrderStatusUpdate,
    SalesOrderCreate,
    SalesOrderStatusUpdate,
)
from app.services.auth_service import record_audit_log
from app.services.inventory_service import apply_stock_change

logger = get_logger(__name__)

_PO_TRANSITIONS: dict[PurchaseOrderStatus, set[PurchaseOrderStatus]] = {
    PurchaseOrderStatus.DRAFT: {
        PurchaseOrderStatus.ORDERED,
        PurchaseOrderStatus.CANCELLED,
    },
    PurchaseOrderStatus.ORDERED: {
        PurchaseOrderStatus.PARTIALLY_RECEIVED,
        PurchaseOrderStatus.RECEIVED,
        PurchaseOrderStatus.CANCELLED,
    },
    PurchaseOrderStatus.PARTIALLY_RECEIVED: {
        PurchaseOrderStatus.PARTIALLY_RECEIVED,
        PurchaseOrderStatus.RECEIVED,
        PurchaseOrderStatus.CANCELLED,
    },
    PurchaseOrderStatus.RECEIVED: set(),
    PurchaseOrderStatus.CANCELLED: set(),
}

_SO_TRANSITIONS: dict[SalesOrderStatus, set[SalesOrderStatus]] = {
    SalesOrderStatus.DRAFT: {SalesOrderStatus.PROCESSING},
    SalesOrderStatus.PROCESSING: {SalesOrderStatus.SHIPPED},
    SalesOrderStatus.SHIPPED: {SalesOrderStatus.DELIVERED},
    SalesOrderStatus.DELIVERED: set(),
}


def _generate_order_number(prefix: str) -> str:
    date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"{prefix}-{date_part}-{secrets.token_hex(2).upper()}"


def list_purchase_orders(db: Session, status: PurchaseOrderStatus | None = None) -> list[PurchaseOrder]:
    stmt = (
        select(PurchaseOrder)
        .options(
            joinedload(PurchaseOrder.supplier),
            joinedload(PurchaseOrder.created_by),
            joinedload(PurchaseOrder.items).joinedload(PurchaseOrderItem.product),
        )
        .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
    )
    if status is not None:
        stmt = stmt.where(PurchaseOrder.status == status)
    return list(db.scalars(stmt).unique().all())


def get_purchase_order(db: Session, po_id: int) -> PurchaseOrder:
    po = db.scalar(
        select(PurchaseOrder)
        .options(
            joinedload(PurchaseOrder.supplier),
            joinedload(PurchaseOrder.created_by),
            joinedload(PurchaseOrder.items).joinedload(PurchaseOrderItem.product),
        )
        .where(PurchaseOrder.id == po_id)
    )
    if po is None:
        raise NotFoundError(f"Purchase Order #{po_id} not found.")
    return po


def create_purchase_order(
    db: Session,
    payload: PurchaseOrderCreate,
    actor: User,
    ip_address: str | None = None,
) -> PurchaseOrder:
    supplier = db.get(Supplier, payload.supplier_id)
    if supplier is None:
        raise NotFoundError(f"Supplier #{payload.supplier_id} not found.")

    try:
        total = Decimal("0.00")
        po = PurchaseOrder(
            po_number=_generate_order_number("PO"),
            supplier_id=supplier.id,
            created_by_id=actor.id,
            status=PurchaseOrderStatus.DRAFT,
            notes=payload.notes.strip(),
            total_amount=Decimal("0.00"),
        )
        db.add(po)
        db.flush()

        for item_in in payload.items:
            product = db.get(Product, item_in.product_id)
            if product is None:
                raise NotFoundError(f"Product #{item_in.product_id} not found.")
            unit_cost = item_in.unit_cost if item_in.unit_cost is not None else product.cost_price
            line_total = unit_cost * item_in.quantity_ordered
            total += line_total
            db.add(
                PurchaseOrderItem(
                    purchase_order_id=po.id,
                    product_id=product.id,
                    quantity_ordered=item_in.quantity_ordered,
                    quantity_received=0,
                    unit_cost=unit_cost,
                )
            )

        po.total_amount = total
        record_audit_log(
            db,
            action="PO_CREATED",
            resource_type="purchase_order",
            resource_id=po.id,
            details=f"Created Draft PO {po.po_number} for '{supplier.vendor_name}' total=${total:.2f}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        return get_purchase_order(db, po.id)
    except (NotFoundError, ValidationError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to create purchase order")
        raise RuntimeError("Database error creating purchase order.") from exc


def transition_purchase_order(
    db: Session,
    po_id: int,
    payload: PurchaseOrderStatusUpdate,
    actor: User,
    ip_address: str | None = None,
) -> PurchaseOrder:
    try:
        po = db.scalar(
            select(PurchaseOrder)
            .options(joinedload(PurchaseOrder.items))
            .where(PurchaseOrder.id == po_id)
            .with_for_update()
        )
        if po is None:
            raise NotFoundError(f"Purchase Order #{po_id} not found.")

        target_status = payload.status
        allowed = _PO_TRANSITIONS.get(po.status, set())
        if target_status not in allowed:
            raise InvalidStateTransitionError(
                f"Cannot transition Purchase Order {po.po_number} from '{po.status.value}' to '{target_status.value}'."
            )

        now = utc_now()
        if target_status == PurchaseOrderStatus.ORDERED:
            po.ordered_at = now
            po.approved_by_id = actor.id
            po.status = PurchaseOrderStatus.ORDERED

        elif target_status == PurchaseOrderStatus.CANCELLED:
            po.status = PurchaseOrderStatus.CANCELLED

        elif target_status == PurchaseOrderStatus.PARTIALLY_RECEIVED:
            if not payload.received_items:
                raise ValidationError(
                    "Specify 'received_items' with quantities when marking a PO as Partially Received."
                )
            item_map = {item.product_id: item for item in po.items}
            product_ids = sorted(req.product_id for req in payload.received_items)
            locked_products = {
                p.id: p
                for p in db.scalars(
                    select(Product).where(Product.id.in_(product_ids)).order_by(Product.id).with_for_update()
                ).all()
            }
            for req in payload.received_items:
                item = item_map.get(req.product_id)
                if item is None:
                    raise NotFoundError(f"Product #{req.product_id} is not on Purchase Order {po.po_number}.")
                remaining = item.quantity_ordered - item.quantity_received
                if req.quantity_received_now > remaining:
                    raise ValidationError(
                        f"Cannot receive {req.quantity_received_now} units for product #{req.product_id}; "
                        f"only {remaining} remaining."
                    )
                product = locked_products[req.product_id]
                item.quantity_received += req.quantity_received_now
                apply_stock_change(
                    db,
                    product=product,
                    movement_type=MovementType.INBOUND,
                    quantity=req.quantity_received_now,
                    delta=req.quantity_received_now,
                    reason=f"Purchase Order {po.po_number} partial receipt",
                    actor=actor,
                    reference_type="PurchaseOrder",
                    reference_id=po.id,
                )

            all_received = all(i.quantity_received >= i.quantity_ordered for i in po.items)
            po.status = PurchaseOrderStatus.RECEIVED if all_received else PurchaseOrderStatus.PARTIALLY_RECEIVED
            if all_received:
                po.received_at = now

        elif target_status == PurchaseOrderStatus.RECEIVED:
            product_ids = sorted(i.product_id for i in po.items)
            locked_products = {
                p.id: p
                for p in db.scalars(
                    select(Product).where(Product.id.in_(product_ids)).order_by(Product.id).with_for_update()
                ).all()
            }
            for item in po.items:
                remaining = item.quantity_ordered - item.quantity_received
                if remaining > 0:
                    product = locked_products[item.product_id]
                    item.quantity_received = item.quantity_ordered
                    apply_stock_change(
                        db,
                        product=product,
                        movement_type=MovementType.INBOUND,
                        quantity=remaining,
                        delta=remaining,
                        reason=f"Purchase Order {po.po_number} received",
                        actor=actor,
                        reference_type="PurchaseOrder",
                        reference_id=po.id,
                    )
            po.status = PurchaseOrderStatus.RECEIVED
            po.received_at = now
            if po.approved_by_id is None:
                po.approved_by_id = actor.id

        record_audit_log(
            db,
            action="PO_STATUS_UPDATED",
            resource_type="purchase_order",
            resource_id=po.id,
            details=f"PO {po.po_number} transitioned to {po.status.value}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        return get_purchase_order(db, po.id)
    except (NotFoundError, InvalidStateTransitionError, ValidationError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to transition purchase order")
        raise RuntimeError("Database error updating purchase order.") from exc


def list_sales_orders(db: Session, status: SalesOrderStatus | None = None) -> list[SalesOrder]:
    stmt = (
        select(SalesOrder)
        .options(
            joinedload(SalesOrder.created_by),
            joinedload(SalesOrder.items).joinedload(SalesOrderItem.product),
        )
        .order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc())
    )
    if status is not None:
        stmt = stmt.where(SalesOrder.status == status)
    return list(db.scalars(stmt).unique().all())


def get_sales_order(db: Session, so_id: int) -> SalesOrder:
    so = db.scalar(
        select(SalesOrder)
        .options(
            joinedload(SalesOrder.created_by),
            joinedload(SalesOrder.items).joinedload(SalesOrderItem.product),
        )
        .where(SalesOrder.id == so_id)
    )
    if so is None:
        raise NotFoundError(f"Sales Order #{so_id} not found.")
    return so


def create_sales_order(
    db: Session,
    payload: SalesOrderCreate,
    actor: User,
    ip_address: str | None = None,
) -> SalesOrder:
    try:
        total = Decimal("0.00")
        so = SalesOrder(
            so_number=_generate_order_number("SO"),
            customer_name=payload.customer_name.strip(),
            customer_email=payload.customer_email.lower() if payload.customer_email else None,
            shipping_address=payload.shipping_address.strip(),
            created_by_id=actor.id,
            status=SalesOrderStatus.DRAFT,
            notes=payload.notes.strip(),
            total_amount=Decimal("0.00"),
        )
        db.add(so)
        db.flush()

        for item_in in payload.items:
            product = db.get(Product, item_in.product_id)
            if product is None:
                raise NotFoundError(f"Product #{item_in.product_id} not found.")
            unit_price = item_in.unit_price if item_in.unit_price is not None else product.unit_price
            total += unit_price * item_in.quantity
            db.add(
                SalesOrderItem(
                    sales_order_id=so.id,
                    product_id=product.id,
                    quantity=item_in.quantity,
                    unit_price=unit_price,
                )
            )

        so.total_amount = total
        record_audit_log(
            db,
            action="SO_CREATED",
            resource_type="sales_order",
            resource_id=so.id,
            details=f"Created Draft SO {so.so_number} for '{so.customer_name}' total=${total:.2f}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        return get_sales_order(db, so.id)
    except (NotFoundError, ValidationError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to create sales order")
        raise RuntimeError("Database error creating sales order.") from exc


def transition_sales_order(
    db: Session,
    so_id: int,
    payload: SalesOrderStatusUpdate,
    actor: User,
    ip_address: str | None = None,
) -> SalesOrder:
    try:
        so = db.scalar(
            select(SalesOrder)
            .options(joinedload(SalesOrder.items))
            .where(SalesOrder.id == so_id)
            .with_for_update()
        )
        if so is None:
            raise NotFoundError(f"Sales Order #{so_id} not found.")

        target_status = payload.status
        allowed = _SO_TRANSITIONS.get(so.status, set())
        if target_status not in allowed:
            raise InvalidStateTransitionError(
                f"Cannot transition Sales Order {so.so_number} from '{so.status.value}' to '{target_status.value}'."
            )

        now = utc_now()
        if target_status == SalesOrderStatus.PROCESSING:
            product_ids = sorted(item.product_id for item in so.items)
            locked_products = {
                p.id: p
                for p in db.scalars(
                    select(Product).where(Product.id.in_(product_ids)).order_by(Product.id).with_for_update()
                ).all()
            }

            shortfalls: list[str] = []
            for item in so.items:
                product = locked_products.get(item.product_id)
                if product is None:
                    raise NotFoundError(f"Product #{item.product_id} no longer exists.")
                if product.current_stock < item.quantity:
                    shortfalls.append(
                        f"{product.sku} ({product.name}): available={product.current_stock}, requested={item.quantity}"
                    )

            if shortfalls:
                raise InsufficientStockError(
                    "Insufficient stock to process order: " + "; ".join(shortfalls)
                )

            for item in so.items:
                product = locked_products[item.product_id]
                apply_stock_change(
                    db,
                    product=product,
                    movement_type=MovementType.OUTBOUND,
                    quantity=item.quantity,
                    delta=-item.quantity,
                    reason=f"Sales Order {so.so_number} allocated & processing",
                    actor=actor,
                    reference_type="SalesOrder",
                    reference_id=so.id,
                )

            so.status = SalesOrderStatus.PROCESSING
            so.processed_at = now
            so.approved_by_id = actor.id

        elif target_status == SalesOrderStatus.SHIPPED:
            so.status = SalesOrderStatus.SHIPPED
            so.shipped_at = now

        elif target_status == SalesOrderStatus.DELIVERED:
            so.status = SalesOrderStatus.DELIVERED
            so.delivered_at = now

        record_audit_log(
            db,
            action="SO_STATUS_UPDATED",
            resource_type="sales_order",
            resource_id=so.id,
            details=f"SO {so.so_number} transitioned to {so.status.value}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        return get_sales_order(db, so.id)
    except (NotFoundError, InvalidStateTransitionError, InsufficientStockError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to transition sales order")
        raise RuntimeError("Database error updating sales order.") from exc
