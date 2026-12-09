"""Supplier management API endpoints."""

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, require_roles
from app.db.session import get_db
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.schemas.supplier import SupplierCreate, SupplierOut, SupplierUpdate
from app.services import supplier_service

router = APIRouter(tags=["Suppliers"])


@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(
    active_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF, check_csrf=False)),
) -> list[Supplier]:
    return supplier_service.list_suppliers(db, active_only=active_only)


@router.post("/suppliers", response_model=SupplierOut, status_code=status.HTTP_201_CREATED)
def create_supplier(
    payload: SupplierCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER)),
) -> Supplier:
    return supplier_service.create_supplier(db, payload, actor=actor, ip_address=get_client_ip(request))


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
def update_supplier(
    supplier_id: int,
    payload: SupplierUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER)),
) -> Supplier:
    return supplier_service.update_supplier(
        db, supplier_id, payload, actor=actor, ip_address=get_client_ip(request)
    )


@router.delete("/suppliers/{supplier_id}", status_code=status.HTTP_200_OK)
def delete_supplier(
    supplier_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER)),
) -> dict:
    supplier_service.delete_supplier(db, supplier_id, actor=actor, ip_address=get_client_ip(request))
    return {"message": f"Supplier #{supplier_id} deleted."}
