"""Product catalog, stock movement, and CSV export API endpoints."""

import csv
import io
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_tenant_org_id, require_permission, require_roles
from app.db.session import get_db
from app.models.product import MovementType, Product, StockMovement
from app.models.user import INTERNAL_READ_ROLES, MANAGER_AND_ABOVE_ROLES, OPERATIONAL_ROLES, User, UserRole
from app.schemas.product import (
    ProductCreate,
    ProductOut,
    ProductUpdate,
    StockAdjustmentRequest,
    StockMovementOut,
)
from app.services import inventory_service

router = APIRouter(tags=["Inventory & Stock"])


@router.get("/products", response_model=list[ProductOut])
def list_products(
    search: str | None = Query(default=None, max_length=100),
    category: str | None = Query(default=None, max_length=100),
    low_stock_only: bool = Query(default=False),
    include_inactive: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_inventory", check_csrf=False)),
) -> list[Product]:
    return inventory_service.list_products(
        db,
        search=search,
        category=category,
        low_stock_only=low_stock_only,
        include_inactive=include_inactive,
        organization_id=get_tenant_org_id(user),
    )


@router.get("/products/low-stock", response_model=list[ProductOut])
def list_low_stock_products(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_inventory", check_csrf=False)),
) -> list[Product]:
    return inventory_service.list_low_stock_products(db, organization_id=get_tenant_org_id(user))


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(
    product_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_inventory", check_csrf=False)),
) -> Product:
    return inventory_service.get_product(db, product_id, organization_id=get_tenant_org_id(user))


@router.post("/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("add_inventory")),
) -> Product:
    return inventory_service.create_product(db, payload, actor=actor, ip_address=get_client_ip(request))


@router.patch("/products/{product_id}", response_model=ProductOut)
def update_product(
    product_id: int,
    payload: ProductUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("edit_inventory")),
) -> Product:
    return inventory_service.update_product(
        db, product_id, payload, actor=actor, ip_address=get_client_ip(request)
    )


@router.delete("/products/{product_id}", status_code=status.HTTP_200_OK)
def delete_product(
    product_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("delete_inventory")),
) -> dict:
    inventory_service.delete_product(db, product_id, actor=actor, ip_address=get_client_ip(request))
    return {"message": f"Product #{product_id} deleted."}


@router.post("/products/{product_id}/movements", response_model=StockMovementOut, status_code=status.HTTP_201_CREATED)
def record_stock_movement(
    product_id: int,
    payload: StockAdjustmentRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*OPERATIONAL_ROLES)),
) -> StockMovement:
    return inventory_service.adjust_stock(
        db, product_id, payload, actor=actor, ip_address=get_client_ip(request)
    )


@router.get("/stock-movements", response_model=list[StockMovementOut])
def list_stock_movements(
    product_id: int | None = Query(default=None, gt=0),
    movement_type: MovementType | None = Query(default=None),
    limit: int = Query(default=150, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*INTERNAL_READ_ROLES, check_csrf=False)),
) -> list[StockMovement]:
    return inventory_service.list_stock_movements(
        db,
        product_id=product_id,
        movement_type=movement_type,
        organization_id=get_tenant_org_id(user),
        limit=limit,
    )


@router.get("/stock-movements/export")
def export_stock_movements_csv(
    product_id: int | None = Query(default=None, gt=0),
    movement_type: MovementType | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("export_data", check_csrf=False)),
) -> Response:
    """Export filtered stock movement ledger as CSV for accounting audits."""
    rows = inventory_service.list_stock_movements(
        db,
        product_id=product_id,
        movement_type=movement_type,
        organization_id=get_tenant_org_id(user),
        limit=1000,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ID",
            "Timestamp (UTC)",
            "SKU",
            "Product",
            "Movement Type",
            "Quantity",
            "Delta",
            "Stock Before",
            "Stock After",
            "User",
            "Reference Type",
            "Reference ID",
            "Reason",
        ]
    )
    for m in rows:
        writer.writerow(
            [
                m.id,
                m.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                m.product.sku if m.product else "",
                m.product.name if m.product else "",
                m.movement_type.value,
                m.quantity,
                m.quantity_delta,
                m.stock_before,
                m.stock_after,
                m.user.username if m.user else "system",
                m.reference_type or "",
                m.reference_id or "",
                m.reason,
            ]
        )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="stock-movements-{stamp}.csv"'},
    )
