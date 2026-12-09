"""Enterprise API routes: multi-warehouse transfers, Excel/CSV import, support tickets, org plans, and backup restore."""

from typing import Literal

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_tenant_org_id, require_permission, require_roles
from app.core.exceptions import NotFoundError
from app.db.session import get_db
from app.models.enterprise import Organization
from app.models.user import INTERNAL_READ_ROLES, MANAGER_AND_ABOVE_ROLES, OPERATIONAL_ROLES, PRIVILEGED_ADMIN_ROLES, User, UserRole
from app.services import enterprise_service
from app.services.auth_service import record_audit_log

router = APIRouter(tags=["Enterprise Operations"])


class WarehouseCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=140)
    city: str = Field(default="", max_length=100)
    address: str = Field(default="", max_length=1000)
    manager_id: int | None = Field(default=None, gt=0)


class WarehouseStockSet(BaseModel):
    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., ge=0)
    bin_location: str = Field(default="A1-01", max_length=64)


class StockTransferCreate(BaseModel):
    from_warehouse_id: int = Field(..., gt=0)
    to_warehouse_id: int = Field(..., gt=0)
    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0)
    notes: str = Field(default="", max_length=500)


class StockTransferAction(BaseModel):
    action: Literal["complete", "reject"]


class SupportTicketCreate(BaseModel):
    subject: str = Field(..., min_length=3, max_length=200)
    category: str = Field(default="Technical", max_length=60)
    priority: Literal["Low", "Normal", "High", "Critical"] = "Normal"
    message: str = Field(..., min_length=5, max_length=4000)


class SupportTicketUpdate(BaseModel):
    status: Literal["Open", "In Progress", "Resolved"]
    resolution_note: str = Field(default="", max_length=2000)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    plan_tier: Literal["Trial", "Starter", "Growth", "Enterprise"] | None = None
    subscription_status: Literal["Active", "Trialing", "Suspended"] | None = None
    max_users: int | None = Field(default=None, ge=1, le=10000)
    max_skus: int | None = Field(default=None, ge=1, le=1000000)
    gstin: str | None = Field(default=None, max_length=32)
    state_code: str | None = Field(default=None, max_length=8)
    contact_email: str | None = Field(default=None, max_length=255)


class BackupRestoreRequest(BaseModel):
    backup: dict
    dry_run: bool = True


# ---------- Warehouses & Transfers ----------

@router.get("/warehouses")
def list_warehouses(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*INTERNAL_READ_ROLES, check_csrf=False)),
) -> list[dict]:
    items = enterprise_service.list_warehouses(db, organization_id=get_tenant_org_id(user))
    return [
        {
            "id": w.id,
            "code": w.code,
            "name": w.name,
            "city": w.city,
            "address": w.address,
            "manager_id": w.manager_id,
            "manager_name": w.manager.full_name if w.manager else "Unassigned",
            "is_active": w.is_active,
        }
        for w in items
    ]


@router.post("/warehouses", status_code=status.HTTP_201_CREATED)
def create_warehouse(
    payload: WarehouseCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("manage_warehouses")),
) -> dict:
    w = enterprise_service.create_warehouse(
        db,
        code=payload.code,
        name=payload.name,
        city=payload.city,
        address=payload.address,
        manager_id=payload.manager_id,
        actor=actor,
        ip_address=get_client_ip(request),
    )
    return {"id": w.id, "code": w.code, "name": w.name, "city": w.city}


@router.get("/warehouses/stocks")
def list_warehouse_stocks(
    warehouse_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*INTERNAL_READ_ROLES, check_csrf=False)),
) -> list[dict]:
    rows = enterprise_service.list_warehouse_stocks(
        db,
        warehouse_id=warehouse_id,
        organization_id=get_tenant_org_id(user),
    )
    return [
        {
            "id": r.id,
            "warehouse_id": r.warehouse_id,
            "warehouse_code": r.warehouse.code,
            "warehouse_name": r.warehouse.name,
            "product_id": r.product_id,
            "sku": r.product.sku,
            "product_name": r.product.name,
            "quantity": r.quantity,
            "bin_location": r.bin_location,
        }
        for r in rows
    ]


@router.put("/warehouses/{warehouse_id}/stocks")
def set_warehouse_stock(
    warehouse_id: int,
    payload: WarehouseStockSet,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("manage_warehouses")),
) -> dict:
    ws = enterprise_service.set_warehouse_stock(
        db,
        warehouse_id=warehouse_id,
        product_id=payload.product_id,
        quantity=payload.quantity,
        bin_location=payload.bin_location,
        actor=actor,
        ip_address=get_client_ip(request),
    )
    return {"id": ws.id, "warehouse_id": ws.warehouse_id, "product_id": ws.product_id, "quantity": ws.quantity, "bin_location": ws.bin_location}


@router.get("/warehouses/transfers")
def list_transfers(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*INTERNAL_READ_ROLES, check_csrf=False)),
) -> list[dict]:
    items = enterprise_service.list_transfers(db, organization_id=get_tenant_org_id(user))
    return [
        {
            "id": t.id,
            "transfer_number": t.transfer_number,
            "from_warehouse": t.from_warehouse.code if t.from_warehouse else "",
            "to_warehouse": t.to_warehouse.code if t.to_warehouse else "",
            "sku": t.product.sku if t.product else "",
            "product_name": t.product.name if t.product else "",
            "quantity": t.quantity,
            "status": t.status,
            "notes": t.notes,
            "created_at": t.created_at.isoformat(),
        }
        for t in items
    ]


@router.post("/warehouses/transfers", status_code=status.HTTP_201_CREATED)
def create_transfer(
    payload: StockTransferCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*OPERATIONAL_ROLES)),
) -> dict:
    t = enterprise_service.create_stock_transfer(
        db,
        from_warehouse_id=payload.from_warehouse_id,
        to_warehouse_id=payload.to_warehouse_id,
        product_id=payload.product_id,
        quantity=payload.quantity,
        notes=payload.notes,
        actor=actor,
        ip_address=get_client_ip(request),
    )
    return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status}


@router.patch("/warehouses/transfers/{transfer_id}")
def resolve_transfer(
    transfer_id: int,
    payload: StockTransferAction,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*MANAGER_AND_ABOVE_ROLES)),
) -> dict:
    t = enterprise_service.transition_stock_transfer(
        db,
        transfer_id=transfer_id,
        action=payload.action,
        actor=actor,
        ip_address=get_client_ip(request),
    )
    return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status}


# ---------- Bulk Product Import (.xlsx / .csv) ----------

@router.get("/products/import/template")
def download_import_template(
    _user: User = Depends(require_roles(*INTERNAL_READ_ROLES, check_csrf=False)),
) -> Response:
    xlsx_bytes = enterprise_service.build_import_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="zenostock-import-template.xlsx"'},
    )


@router.post("/products/import")
async def import_products(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("add_inventory")),
) -> dict:
    raw = await file.read()
    return enterprise_service.import_products_from_file(
        db,
        filename=file.filename or "upload.csv",
        raw_bytes=raw,
        actor=actor,
        ip_address=get_client_ip(request),
    )


# ---------- Support Tickets ----------

@router.get("/support/tickets")
def list_tickets(
    db: Session = Depends(get_db),
    user: User = Depends(
        require_roles(
            *INTERNAL_READ_ROLES,
            UserRole.CUSTOMER,
            check_csrf=False,
        )
    ),
) -> list[dict]:
    items = enterprise_service.list_support_tickets(db, user)
    return [
        {
            "id": t.id,
            "ticket_number": t.ticket_number,
            "subject": t.subject,
            "category": t.category,
            "priority": t.priority,
            "status": t.status,
            "message": t.message,
            "resolution_note": t.resolution_note,
            "created_by": t.user.full_name if t.user else "User",
            "created_at": t.created_at.isoformat(),
        }
        for t in items
    ]


@router.post("/support/tickets", status_code=status.HTTP_201_CREATED)
def submit_ticket(
    payload: SupportTicketCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_roles(
            *INTERNAL_READ_ROLES,
            UserRole.CUSTOMER,
        )
    ),
) -> dict:
    t = enterprise_service.create_support_ticket(
        db,
        subject=payload.subject,
        category=payload.category,
        priority=payload.priority,
        message=payload.message,
        actor=user,
        ip_address=get_client_ip(request),
    )
    return {"id": t.id, "ticket_number": t.ticket_number, "status": t.status}


@router.patch("/support/tickets/{ticket_id}")
def update_ticket(
    ticket_id: int,
    payload: SupportTicketUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES, UserRole.MANAGER)),
) -> dict:
    t = enterprise_service.update_support_ticket(
        db,
        ticket_id=ticket_id,
        status_val=payload.status,
        resolution_note=payload.resolution_note,
        actor=actor,
        ip_address=get_client_ip(request),
    )
    return {"id": t.id, "ticket_number": t.ticket_number, "status": t.status}


# ---------- Subscription / Organization & Verified Restore ----------

@router.get("/admin/organization")
def get_my_organization(
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES, UserRole.AUDITOR, check_csrf=False)),
) -> dict:
    overview = enterprise_service.get_organization_overview(db, admin.organization_id)
    if overview is None:
        raise NotFoundError("No organization found.")
    return overview


@router.patch("/admin/organization/{org_id}")
def update_organization(
    org_id: int,
    payload: OrganizationUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES)),
) -> dict:
    org = db.get(Organization, org_id)
    if org is None or (admin.role != UserRole.SUPER_ADMIN and admin.organization_id != org.id):
        raise NotFoundError(f"Organization #{org_id} not found.")

    data = payload.model_dump(exclude_unset=True)
    for field, val in data.items():
        setattr(org, field, val)

    record_audit_log(
        db,
        action="ORGANIZATION_UPDATED",
        resource_type="organization",
        resource_id=org.id,
        details=f"Updated organization '{org.name}' plan={org.plan_tier} status={org.subscription_status}",
        user=admin,
        ip_address=get_client_ip(request),
    )
    db.commit()
    return enterprise_service.get_organization_overview(db, org.id) or {}


@router.post("/admin/restore")
def restore_backup(
    payload: BackupRestoreRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES)),
) -> dict:
    return enterprise_service.verify_and_restore_backup(
        db,
        backup_payload=payload.backup,
        dry_run=payload.dry_run,
        actor=admin,
        ip_address=get_client_ip(request),
    )
