"""Purchase Order (Inbound) and Sales Order (Outbound) API endpoints."""

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_client_ip, require_roles
from app.core.exceptions import InsufficientStockError, NotFoundError
from app.db.session import get_db
from app.models.order import PurchaseOrder, PurchaseOrderStatus, SalesOrder, SalesOrderItem, SalesOrderStatus
from app.models.product import Product
from app.models.user import User, UserRole
from app.schemas.order import (
    PurchaseOrderCreate,
    PurchaseOrderOut,
    PurchaseOrderStatusUpdate,
    SalesOrderCreate,
    SalesOrderItemCreate,
    SalesOrderOut,
    SalesOrderStatusUpdate,
)
from app.services import order_service

router = APIRouter(tags=["Orders"])


class PortalOrderItemIn(BaseModel):
    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=100_000)


class PortalOrderCreate(BaseModel):
    shipping_address: str = Field(..., min_length=4, max_length=1000)
    notes: str = Field(default="", max_length=500)
    items: list[PortalOrderItemIn] = Field(..., min_length=1)


@router.get("/purchase-orders", response_model=list[PurchaseOrderOut])
def list_purchase_orders(
    status_filter: PurchaseOrderStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF, check_csrf=False)),
) -> list[PurchaseOrder]:
    return order_service.list_purchase_orders(db, status=status_filter)


@router.post("/purchase-orders", response_model=PurchaseOrderOut, status_code=status.HTTP_201_CREATED)
def create_purchase_order(
    payload: PurchaseOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF)),
) -> PurchaseOrder:
    return order_service.create_purchase_order(db, payload, actor=actor, ip_address=get_client_ip(request))


@router.patch("/purchase-orders/{po_id}/status", response_model=PurchaseOrderOut)
def update_purchase_order_status(
    po_id: int,
    payload: PurchaseOrderStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER)),
) -> PurchaseOrder:
    return order_service.transition_purchase_order(
        db, po_id, payload, actor=actor, ip_address=get_client_ip(request)
    )


@router.get("/sales-orders", response_model=list[SalesOrderOut])
def list_sales_orders(
    status_filter: SalesOrderStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF, check_csrf=False)),
) -> list[SalesOrder]:
    return order_service.list_sales_orders(db, status=status_filter)


@router.post("/sales-orders", response_model=SalesOrderOut, status_code=status.HTTP_201_CREATED)
def create_sales_order(
    payload: SalesOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF)),
) -> SalesOrder:
    return order_service.create_sales_order(db, payload, actor=actor, ip_address=get_client_ip(request))


@router.patch("/sales-orders/{so_id}/status", response_model=SalesOrderOut)
def update_sales_order_status(
    so_id: int,
    payload: SalesOrderStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER)),
) -> SalesOrder:
    return order_service.transition_sales_order(
        db, so_id, payload, actor=actor, ip_address=get_client_ip(request)
    )


@router.get("/portal/orders", response_model=list[SalesOrderOut])
def list_my_portal_orders(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER, UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF, check_csrf=False)),
) -> list[SalesOrder]:
    """List sales orders belonging to the signed-in Customer."""
    stmt = (
        select(SalesOrder)
        .options(joinedload(SalesOrder.items).joinedload(SalesOrderItem.product))
        .where(SalesOrder.created_by_id == current_user.id)
        .order_by(SalesOrder.created_at.desc())
    )
    return list(db.scalars(stmt).unique().all())


@router.post("/portal/orders", response_model=SalesOrderOut, status_code=status.HTTP_201_CREATED)
def place_portal_order(
    payload: PortalOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER, UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF)),
) -> SalesOrder:
    """Allow a signed-in Customer to place an order after checking live stock availability."""
    for item in payload.items:
        prod = db.get(Product, item.product_id)
        if prod is None or not prod.is_active:
            raise NotFoundError(f"Product #{item.product_id} is unavailable.")
        if prod.current_stock < item.quantity:
            raise InsufficientStockError(
                f"Only {prod.current_stock} units of {prod.name} ({prod.sku}) are currently in stock."
            )

    so_payload = SalesOrderCreate(
        customer_name=current_user.full_name,
        customer_email=current_user.email,
        shipping_address=payload.shipping_address,
        notes=payload.notes,
        items=[SalesOrderItemCreate(product_id=i.product_id, quantity=i.quantity) for i in payload.items],
    )
    return order_service.create_sales_order(db, so_payload, actor=current_user, ip_address=get_client_ip(request))
