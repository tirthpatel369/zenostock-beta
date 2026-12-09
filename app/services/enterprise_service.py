"""Enterprise services: multi-warehouse stock/transfers, Excel/CSV import, support tickets, and backup restore."""

import csv
import io
import json
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook, load_workbook
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import (
    ConflictError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from app.core.logging_config import get_logger
from app.db.base import utc_now
from app.models.enterprise import Organization, StockTransfer, SupportTicket, Warehouse, WarehouseStock
from app.models.product import MovementType, Product, StockMovement
from app.models.settings import SystemSetting
from app.models.user import User, UserRole
from app.schemas.product import ProductCreate
from app.services.auth_service import record_audit_log
from app.services.inventory_service import create_product

logger = get_logger(__name__)

MAX_IMPORT_BYTES = 2 * 1024 * 1024  # 2 MB upload limit


# ---------- Multi-Warehouse & Inter-Warehouse Transfers ----------

def list_warehouses(db: Session, organization_id: int | None = None) -> list[Warehouse]:
    stmt = (
        select(Warehouse)
        .options(joinedload(Warehouse.manager))
        .order_by(Warehouse.id.asc())
    )
    if organization_id is not None:
        stmt = stmt.where(Warehouse.organization_id == organization_id)
    return list(db.scalars(stmt).all())


def create_warehouse(
    db: Session,
    *,
    code: str,
    name: str,
    city: str,
    address: str,
    manager_id: int | None,
    actor: User,
    ip_address: str | None = None,
) -> Warehouse:
    clean_code = code.strip().upper()
    if len(clean_code) < 2:
        raise ValidationError("Warehouse code must be at least 2 characters.")
    if manager_id is not None and db.get(User, manager_id) is None:
        raise NotFoundError(f"Manager user #{manager_id} not found.")
    try:
        wh = Warehouse(
            organization_id=actor.organization_id,
            code=clean_code,
            name=name.strip(),
            city=city.strip(),
            address=address.strip(),
            manager_id=manager_id,
            is_active=True,
        )
        db.add(wh)
        db.flush()
        record_audit_log(
            db,
            action="WAREHOUSE_CREATED",
            resource_type="warehouse",
            resource_id=wh.id,
            details=f"Created warehouse {wh.code} ({wh.name})",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(wh)
        return wh
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"Warehouse code '{clean_code}' already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise RuntimeError("Database error creating warehouse.") from exc


def list_warehouse_stocks(
    db: Session,
    *,
    warehouse_id: int | None = None,
    organization_id: int | None = None,
) -> list[WarehouseStock]:
    stmt = (
        select(WarehouseStock)
        .join(Warehouse, WarehouseStock.warehouse_id == Warehouse.id)
        .options(joinedload(WarehouseStock.warehouse), joinedload(WarehouseStock.product))
        .order_by(WarehouseStock.warehouse_id.asc(), WarehouseStock.product_id.asc())
    )
    if organization_id is not None:
        stmt = stmt.where(Warehouse.organization_id == organization_id)
    if warehouse_id is not None:
        stmt = stmt.where(WarehouseStock.warehouse_id == warehouse_id)
    return list(db.scalars(stmt).all())


def set_warehouse_stock(
    db: Session,
    *,
    warehouse_id: int,
    product_id: int,
    quantity: int,
    bin_location: str,
    actor: User,
    ip_address: str | None = None,
) -> WarehouseStock:
    if quantity < 0:
        raise ValidationError("Warehouse stock quantity cannot be negative.")
    org_scope = None if actor.role == UserRole.SUPER_ADMIN else actor.organization_id
    wh = db.get(Warehouse, warehouse_id)
    prod = db.get(Product, product_id)
    if wh is None or (org_scope is not None and wh.organization_id != org_scope):
        raise NotFoundError(f"Warehouse #{warehouse_id} not found.")
    if prod is None or (org_scope is not None and prod.organization_id != org_scope):
        raise NotFoundError(f"Product #{product_id} not found.")

    ws = db.scalar(
        select(WarehouseStock).where(
            WarehouseStock.warehouse_id == warehouse_id,
            WarehouseStock.product_id == product_id,
        )
    )
    if ws is None:
        ws = WarehouseStock(
            warehouse_id=warehouse_id,
            product_id=product_id,
            quantity=quantity,
            bin_location=bin_location.strip() or f"{wh.code}-A1",
        )
        db.add(ws)
    else:
        ws.quantity = quantity
        if bin_location.strip():
            ws.bin_location = bin_location.strip()

    record_audit_log(
        db,
        action="WAREHOUSE_STOCK_UPDATED",
        resource_type="warehouse_stock",
        resource_id=f"{wh.code}:{prod.sku}",
        details=f"Set {prod.sku} qty={quantity} @ {wh.code} ({ws.bin_location})",
        user=actor,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(ws)
    return ws


def list_transfers(db: Session, organization_id: int | None = None) -> list[StockTransfer]:
    stmt = (
        select(StockTransfer)
        .options(
            joinedload(StockTransfer.from_warehouse),
            joinedload(StockTransfer.to_warehouse),
            joinedload(StockTransfer.product),
            joinedload(StockTransfer.requested_by),
            joinedload(StockTransfer.approved_by),
        )
        .order_by(StockTransfer.created_at.desc(), StockTransfer.id.desc())
    )
    if organization_id is not None:
        stmt = stmt.where(StockTransfer.organization_id == organization_id)
    return list(db.scalars(stmt).all())


def create_stock_transfer(
    db: Session,
    *,
    from_warehouse_id: int,
    to_warehouse_id: int,
    product_id: int,
    quantity: int,
    notes: str,
    actor: User,
    ip_address: str | None = None,
) -> StockTransfer:
    if from_warehouse_id == to_warehouse_id:
        raise ValidationError("Source and destination warehouses must be different.")
    if quantity <= 0:
        raise ValidationError("Transfer quantity must be greater than zero.")

    org_scope = None if actor.role == UserRole.SUPER_ADMIN else actor.organization_id
    src = db.get(Warehouse, from_warehouse_id)
    dst = db.get(Warehouse, to_warehouse_id)
    prod = db.get(Product, product_id)
    if src is None or (org_scope is not None and src.organization_id != org_scope):
        raise NotFoundError(f"Source warehouse #{from_warehouse_id} not found.")
    if dst is None or (org_scope is not None and dst.organization_id != org_scope):
        raise NotFoundError(f"Destination warehouse #{to_warehouse_id} not found.")
    if prod is None or (org_scope is not None and prod.organization_id != org_scope):
        raise NotFoundError(f"Product #{product_id} not found.")

    src_stock = db.scalar(
        select(WarehouseStock).where(
            WarehouseStock.warehouse_id == from_warehouse_id,
            WarehouseStock.product_id == product_id,
        )
    )
    available = src_stock.quantity if src_stock else 0
    if available < quantity:
        raise InsufficientStockError(
            f"Insufficient stock at {src.code} for {prod.sku}: available={available}, requested={quantity}."
        )

    transfer = StockTransfer(
        organization_id=actor.organization_id,
        transfer_number=f"TRF-{secrets.token_hex(3).upper()}",
        from_warehouse_id=from_warehouse_id,
        to_warehouse_id=to_warehouse_id,
        product_id=product_id,
        quantity=quantity,
        status="Pending",
        requested_by_id=actor.id,
        notes=notes.strip(),
    )
    db.add(transfer)
    db.flush()
    record_audit_log(
        db,
        action="TRANSFER_REQUESTED",
        resource_type="stock_transfer",
        resource_id=transfer.transfer_number,
        details=f"Requested {quantity}x {prod.sku} from {src.code} -> {dst.code}",
        user=actor,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(transfer)
    return transfer


def transition_stock_transfer(
    db: Session,
    *,
    transfer_id: int,
    action: str,
    actor: User,
    ip_address: str | None = None,
) -> StockTransfer:
    transfer = db.get(StockTransfer, transfer_id)
    org_scope = None if actor.role == UserRole.SUPER_ADMIN else actor.organization_id
    if transfer is None or (org_scope is not None and transfer.organization_id != org_scope):
        raise NotFoundError(f"Transfer #{transfer_id} not found.")

    if transfer.status in ("Completed", "Rejected"):
        raise ValidationError(f"Transfer {transfer.transfer_number} is already {transfer.status}.")

    if action == "reject":
        transfer.status = "Rejected"
        transfer.approved_by_id = actor.id
        record_audit_log(
            db,
            action="TRANSFER_REJECTED",
            resource_type="stock_transfer",
            resource_id=transfer.transfer_number,
            details=f"Rejected transfer {transfer.transfer_number}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(transfer)
        return transfer

    if action != "complete":
        raise ValidationError("Action must be 'complete' or 'reject'.")

    try:
        src_stock = db.scalar(
            select(WarehouseStock)
            .where(
                WarehouseStock.warehouse_id == transfer.from_warehouse_id,
                WarehouseStock.product_id == transfer.product_id,
            )
            .with_for_update()
        )
        available = src_stock.quantity if src_stock else 0
        if src_stock is None or available < transfer.quantity:
            raise InsufficientStockError(
                f"Cannot complete transfer {transfer.transfer_number}: "
                f"source stock available={available}, required={transfer.quantity}."
            )

        dst_stock = db.scalar(
            select(WarehouseStock)
            .where(
                WarehouseStock.warehouse_id == transfer.to_warehouse_id,
                WarehouseStock.product_id == transfer.product_id,
            )
            .with_for_update()
        )
        src_wh = db.get(Warehouse, transfer.from_warehouse_id)
        dst_wh = db.get(Warehouse, transfer.to_warehouse_id)
        prod = db.get(Product, transfer.product_id)
        assert src_wh and dst_wh and prod

        src_stock.quantity -= transfer.quantity
        if dst_stock is None:
            dst_stock = WarehouseStock(
                warehouse_id=transfer.to_warehouse_id,
                product_id=transfer.product_id,
                quantity=transfer.quantity,
                bin_location=f"{dst_wh.code}-A1",
            )
            db.add(dst_stock)
        else:
            dst_stock.quantity += transfer.quantity

        transfer.status = "Completed"
        transfer.approved_by_id = actor.id
        transfer.completed_at = utc_now()

        db.add(
            StockMovement(
                product_id=prod.id,
                user_id=actor.id,
                movement_type=MovementType.ADJUSTMENT,
                quantity=transfer.quantity,
                quantity_delta=0,
                stock_before=prod.current_stock,
                stock_after=prod.current_stock,
                reason=f"Transfer {transfer.transfer_number}: {transfer.quantity} units {src_wh.code} -> {dst_wh.code}",
                reference_type="Transfer",
                reference_id=transfer.id,
            )
        )
        record_audit_log(
            db,
            action="TRANSFER_COMPLETED",
            resource_type="stock_transfer",
            resource_id=transfer.transfer_number,
            details=f"Completed {transfer.transfer_number}: {transfer.quantity}x {prod.sku} ({src_wh.code} -> {dst_wh.code})",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(transfer)
        return transfer
    except (InsufficientStockError, ValidationError, NotFoundError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Transfer completion failed")
        raise RuntimeError("Database error completing stock transfer.") from exc


# ---------- Excel & CSV Product Import with Validation ----------

IMPORT_HEADERS = [
    "sku",
    "name",
    "category",
    "sub_category",
    "hsn_code",
    "gst_rate",
    "warehouse_bin",
    "unit_price",
    "cost_price",
    "current_stock",
    "reorder_point",
]


def build_import_template_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Products_Import"
    ws.append(IMPORT_HEADERS)
    ws.append([
        "SKU-IMP-101",
        "Industrial Handheld Scanner",
        "Hardware",
        "Finished Goods",
        "84719000",
        18,
        "WH-AMD-A1",
        4200,
        2900,
        25,
        10,
    ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_import_rows(filename: str, raw_bytes: bytes) -> list[dict[str, Any]]:
    lower = (filename or "").lower()
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ValidationError("Import file exceeds the 2 MB limit.")

    if lower.endswith(".csv"):
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValidationError("CSV file must be UTF-8 encoded.") from exc
        reader = csv.DictReader(io.StringIO(text))
        return [
            {str(k or "").strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
            for row in reader
        ]

    if lower.endswith(".xlsx"):
        try:
            wb = load_workbook(filename=io.BytesIO(raw_bytes), read_only=True, data_only=True)
            ws = wb.active
            rows_iter = ws.iter_rows(values_only=True)
            headers = [str(h or "").strip().lower() for h in next(rows_iter, ())]
            if not headers:
                raise ValidationError("Excel sheet has no header row.")
            parsed: list[dict[str, Any]] = []
            for row in rows_iter:
                if row is None or all(cell is None or str(cell).strip() == "" for cell in row):
                    continue
                item = {}
                for idx, h in enumerate(headers):
                    val = row[idx] if idx < len(row) else None
                    item[h] = val.strip() if isinstance(val, str) else val
                parsed.append(item)
            return parsed
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError(f"Could not read Excel workbook: {exc}") from exc

    raise ValidationError("Unsupported file format. Upload a .xlsx or .csv file.")


def import_products_from_file(
    db: Session,
    *,
    filename: str,
    raw_bytes: bytes,
    actor: User,
    ip_address: str | None = None,
) -> dict[str, Any]:
    rows = _parse_import_rows(filename, raw_bytes)
    if not rows:
        raise ValidationError("No data rows found in the uploaded file.")

    existing_skus = {s.upper() for s in db.scalars(select(Product.sku)).all()}
    seen_in_file: set[str] = set()
    errors: list[dict[str, Any]] = []
    created_skus: list[str] = []

    for idx, row in enumerate(rows, start=2):
        raw_sku = str(row.get("sku") or "").strip().upper()
        if raw_sku:
            if raw_sku in seen_in_file:
                errors.append({"row": idx, "sku": raw_sku, "error": f"Duplicate SKU '{raw_sku}' inside uploaded file."})
                continue
            if raw_sku in existing_skus:
                errors.append({"row": idx, "sku": raw_sku, "error": f"SKU '{raw_sku}' already exists in database."})
                continue
            seen_in_file.add(raw_sku)

        try:
            unit_price = Decimal(str(row.get("unit_price") or "0"))
            cost_price = Decimal(str(row.get("cost_price") or "0"))
            gst_rate = Decimal(str(row.get("gst_rate") if row.get("gst_rate") not in (None, "") else "18"))
            stock_val = int(float(row.get("current_stock") or 0))
            reorder_val = int(float(row.get("reorder_point") if row.get("reorder_point") not in (None, "") else 10))
        except (InvalidOperation, TypeError, ValueError) as exc:
            errors.append({"row": idx, "sku": raw_sku or "(auto)", "error": f"Invalid numeric value: {exc}"})
            continue

        try:
            payload = ProductCreate(
                sku=raw_sku or None,
                name=str(row.get("name") or "").strip(),
                category=str(row.get("category") or "General").strip(),
                sub_category=str(row.get("sub_category") or "Finished Goods").strip(),
                hsn_code=str(row.get("hsn_code") or "84710000").strip(),
                gst_rate=gst_rate,
                warehouse_bin=str(row.get("warehouse_bin") or "WH-AMD-A1").strip(),
                unit_price=unit_price,
                cost_price=cost_price,
                current_stock=stock_val,
                reorder_point=reorder_val,
            )
            created = create_product(db, payload, actor=actor, ip_address=ip_address)
            existing_skus.add(created.sku.upper())
            created_skus.append(created.sku)
        except (PydanticValidationError, ConflictError, ValidationError) as exc:
            errors.append({"row": idx, "sku": raw_sku or "(auto)", "error": str(exc)})

    err_buf = io.StringIO()
    err_writer = csv.writer(err_buf)
    err_writer.writerow(["Row", "SKU", "Error"])
    for e in errors:
        err_writer.writerow([e["row"], e["sku"], e["error"]])

    record_audit_log(
        db,
        action="PRODUCTS_BULK_IMPORTED",
        resource_type="product",
        details=f"Imported {len(created_skus)} products from {filename} ({len(errors)} validation errors)",
        user=actor,
        ip_address=ip_address,
    )
    db.commit()

    return {
        "imported_count": len(created_skus),
        "error_count": len(errors),
        "created_skus": created_skus,
        "errors": errors,
        "error_csv": err_buf.getvalue(),
    }


# ---------- Support Tickets ----------

def list_support_tickets(db: Session, actor: User) -> list[SupportTicket]:
    stmt = (
        select(SupportTicket)
        .options(joinedload(SupportTicket.user))
        .order_by(SupportTicket.created_at.desc(), SupportTicket.id.desc())
    )
    if actor.role == UserRole.CUSTOMER:
        stmt = stmt.where(SupportTicket.user_id == actor.id)
    elif actor.role != UserRole.SUPER_ADMIN and actor.organization_id is not None:
        stmt = stmt.where(SupportTicket.organization_id == actor.organization_id)
    return list(db.scalars(stmt).all())


def create_support_ticket(
    db: Session,
    *,
    subject: str,
    category: str,
    priority: str,
    message: str,
    actor: User,
    ip_address: str | None = None,
) -> SupportTicket:
    ticket = SupportTicket(
        ticket_number=f"SUP-{secrets.token_hex(3).upper()}",
        organization_id=actor.organization_id,
        user_id=actor.id,
        subject=subject.strip(),
        category=category.strip() or "General",
        priority=priority.strip() or "Normal",
        status="Open",
        message=message.strip(),
    )
    db.add(ticket)
    db.flush()
    record_audit_log(
        db,
        action="SUPPORT_TICKET_CREATED",
        resource_type="support",
        resource_id=ticket.ticket_number,
        details=f"Created support ticket '{ticket.subject}' ({ticket.priority})",
        user=actor,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(ticket)
    return ticket


def update_support_ticket(
    db: Session,
    *,
    ticket_id: int,
    status_val: str,
    resolution_note: str,
    actor: User,
    ip_address: str | None = None,
) -> SupportTicket:
    ticket = db.get(SupportTicket, ticket_id)
    if ticket is None:
        raise NotFoundError(f"Support ticket #{ticket_id} not found.")
    ticket.status = status_val.strip()
    if resolution_note.strip():
        ticket.resolution_note = resolution_note.strip()
    record_audit_log(
        db,
        action="SUPPORT_TICKET_UPDATED",
        resource_type="support",
        resource_id=ticket.ticket_number,
        details=f"Updated {ticket.ticket_number} -> {ticket.status}",
        user=actor,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(ticket)
    return ticket


# ---------- Verified Backup Verification / Restore ----------

def verify_and_restore_backup(
    db: Session,
    *,
    backup_payload: dict[str, Any],
    dry_run: bool,
    actor: User,
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Validate snapshot schema and optionally restore SystemSettings safely inside a transaction."""
    if not isinstance(backup_payload, dict) or "data" not in backup_payload:
        raise ValidationError("Invalid backup file: missing top-level 'data' object.")

    data = backup_payload["data"]
    if not isinstance(data, dict):
        raise ValidationError("Invalid backup file: 'data' must be an object.")

    required_sections = ("users", "suppliers", "products", "system_settings")
    for sec in required_sections:
        if sec not in data or not isinstance(data[sec], list):
            raise ValidationError(f"Invalid backup file: missing or invalid '{sec}' section.")

    restored_settings = 0
    if not dry_run:
        try:
            for item in data["system_settings"]:
                k = str(item.get("key") or "").strip()
                v = str(item.get("value") or "").strip()
                if not k or not v:
                    continue
                existing = db.scalar(select(SystemSetting).where(SystemSetting.key == k))
                if existing is None:
                    db.add(SystemSetting(key=k, value=v, description=str(item.get("description") or "")))
                else:
                    existing.value = v
                restored_settings += 1
            record_audit_log(
                db,
                action="DATABASE_BACKUP_RESTORED",
                resource_type="system",
                details=f"Verified & restored {restored_settings} system settings from backup snapshot",
                user=actor,
                ip_address=ip_address,
            )
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            raise RuntimeError(f"Restore rolled back due to database error: {exc}") from exc

    return {
        "verified": True,
        "dry_run": dry_run,
        "restored_settings": restored_settings,
        "snapshot_counts": {k: len(data.get(k, [])) for k in ("users", "suppliers", "products", "purchase_orders", "sales_orders", "system_settings")},
    }


def get_organization_overview(db: Session, org_id: int | None) -> dict[str, Any] | None:
    if org_id is None:
        org = db.scalar(select(Organization).order_by(Organization.id.asc()))
    else:
        org = db.get(Organization, org_id)
    if org is None:
        return None
    user_count = db.scalar(select(func.count(User.id)).where(User.organization_id == org.id)) or 0
    sku_count = db.scalar(select(func.count(Product.id)).where(Product.organization_id == org.id)) or 0
    return {
        "id": org.id,
        "name": org.name,
        "slug": org.slug,
        "plan_tier": org.plan_tier,
        "subscription_status": org.subscription_status,
        "max_users": org.max_users,
        "max_skus": org.max_skus,
        "current_users": int(user_count),
        "current_skus": int(sku_count),
        "gstin": org.gstin,
        "state_code": org.state_code,
        "contact_email": org.contact_email,
        "trial_ends_at": org.trial_ends_at.isoformat() if org.trial_ends_at else None,
    }
