"""Supplier and vendor CRUD service."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging_config import get_logger
from app.models.order import PurchaseOrder
from app.models.supplier import Supplier
from app.models.user import User
from app.schemas.supplier import SupplierCreate, SupplierUpdate
from app.services.auth_service import record_audit_log

logger = get_logger(__name__)


def list_suppliers(db: Session, active_only: bool = False) -> list[Supplier]:
    stmt = select(Supplier).order_by(Supplier.vendor_name.asc())
    if active_only:
        stmt = stmt.where(Supplier.is_active.is_(True))
    return list(db.scalars(stmt).all())


def get_supplier(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise NotFoundError(f"Supplier #{supplier_id} not found.")
    return supplier


def create_supplier(
    db: Session,
    payload: SupplierCreate,
    actor: User,
    ip_address: str | None = None,
) -> Supplier:
    try:
        supplier = Supplier(
            vendor_name=payload.vendor_name.strip(),
            contact_person=payload.contact_person.strip(),
            email=payload.email.lower(),
            phone=payload.phone.strip(),
            address=payload.address.strip(),
            payment_terms=payload.payment_terms.strip(),
            is_active=payload.is_active,
        )
        db.add(supplier)
        db.flush()
        record_audit_log(
            db,
            action="SUPPLIER_CREATED",
            resource_type="supplier",
            resource_id=supplier.id,
            details=f"Created supplier '{supplier.vendor_name}'",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(supplier)
        return supplier
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"Supplier '{payload.vendor_name}' already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to create supplier")
        raise RuntimeError("Database error creating supplier.") from exc


def update_supplier(
    db: Session,
    supplier_id: int,
    payload: SupplierUpdate,
    actor: User,
    ip_address: str | None = None,
) -> Supplier:
    supplier = get_supplier(db, supplier_id)
    try:
        data = payload.model_dump(exclude_unset=True)
        for field, value in data.items():
            if isinstance(value, str):
                value = value.lower() if field == "email" else value.strip()
            setattr(supplier, field, value)

        record_audit_log(
            db,
            action="SUPPLIER_UPDATED",
            resource_type="supplier",
            resource_id=supplier.id,
            details=f"Updated supplier '{supplier.vendor_name}'",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(supplier)
        return supplier
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Another supplier with that vendor name already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to update supplier")
        raise RuntimeError("Database error updating supplier.") from exc


def delete_supplier(
    db: Session,
    supplier_id: int,
    actor: User,
    ip_address: str | None = None,
) -> None:
    supplier = get_supplier(db, supplier_id)
    has_orders = db.scalar(
        select(PurchaseOrder.id).where(PurchaseOrder.supplier_id == supplier_id).limit(1)
    )
    if has_orders is not None:
        raise ConflictError(
            "Cannot delete supplier with existing purchase orders. Deactivate the supplier instead."
        )
    try:
        name = supplier.vendor_name
        db.delete(supplier)
        record_audit_log(
            db,
            action="SUPPLIER_DELETED",
            resource_type="supplier",
            resource_id=supplier_id,
            details=f"Deleted supplier '{name}'",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to delete supplier")
        raise RuntimeError("Database error deleting supplier.") from exc
