"""Server-rendered HTML5 routes: public landing, split-screen auth, workspace, bills, brochures, and reports."""

from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_optional_user, get_tenant_org_id
from app.core.config import get_settings
from app.db.session import get_db
from app.models.enterprise import Warehouse
from app.models.order import PurchaseOrder, PurchaseOrderStatus, SalesOrder, SalesOrderItem, SalesOrderStatus
from app.models.product import MovementType, Product, StockMovement
from app.models.supplier import Supplier
from app.models.user import MANAGER_AND_ABOVE_ROLES, PRIVILEGED_ADMIN_ROLES, User, UserRole
from app.services import (
    auth_service,
    enterprise_service,
    inventory_service,
    order_service,
    reporting_service,
    supplier_service,
    system_service,
)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

CURRENCY_SYMBOLS = {
    "USD": "$",
    "INR": "₹",
    "EUR": "€",
    "GBP": "£",
}


def format_money(value: Decimal | float | int | None, symbol: str = "₹") -> str:
    amount = float(value or 0)
    return f"{symbol}{amount:,.2f}"


templates.env.filters["money"] = format_money

router = APIRouter(include_in_schema=False)


def _base_context(
    request: Request,
    db: Session,
    user: User,
    csrf_token: str | None,
    active_page: str,
    breadcrumbs: list[tuple[str, str | None]],
) -> dict:
    settings = get_settings()
    settings_map = system_service.get_settings_map(db)
    currency_code = settings_map.get("default_currency", "INR").upper()
    currency_symbol = CURRENCY_SYMBOLS.get(currency_code, "₹")
    low_stock_enabled = settings_map.get("low_stock_notifications", "enabled").lower() != "disabled"
    if low_stock_enabled:
        low_stock_count, low_stock_items = inventory_service.list_low_stock_nav_summary(
            db, organization_id=get_tenant_org_id(user), limit=6
        )
    else:
        low_stock_count, low_stock_items = 0, []

    return {
        "request": request,
        "app_name": settings.APP_NAME,
        "company_name": settings_map.get("company_name", "ZenoStock Logistics Pvt. Ltd."),
        "company_gstin": settings_map.get("company_gstin", "24AABCU9603R1ZM"),
        "gst_state_code": settings_map.get("gst_state_code", "24"),
        "user": user,
        "csrf_token": csrf_token or "",
        "active_page": active_page,
        "breadcrumbs": breadcrumbs,
        "is_admin": user.role in PRIVILEGED_ADMIN_ROLES,
        "is_manager_or_admin": user.role in MANAGER_AND_ABOVE_ROLES,
        "is_auditor": user.role == UserRole.AUDITOR,
        "is_customer": user.role == UserRole.CUSTOMER,
        "currency_code": currency_code,
        "currency_symbol": currency_symbol,
        "low_stock_notifications": low_stock_enabled,
        "nav_low_stock_count": low_stock_count,
        "nav_low_stock_items": low_stock_items,
    }


@router.get("/", response_class=HTMLResponse)
def landing_page(
    request: Request,
    type: str = Query(default="business"),
    mode: str = Query(default="login"),
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    """Unified entry page: starts with Login/Google SSO/Register and attaches full Home showcase below."""
    user, csrf = auth
    settings = get_settings()
    products = inventory_service.list_products(db, include_inactive=False)
    analytics = reporting_service.get_dashboard_analytics(db, timeframe="6M")
    settings_map = system_service.get_settings_map(db)
    currency_code = settings_map.get("default_currency", "INR").upper()
    currency_symbol = CURRENCY_SYMBOLS.get(currency_code, "₹")
    return templates.TemplateResponse(
        request=request,
        name="landing.html",
        context={
            "request": request,
            "app_name": settings.APP_NAME,
            "user": user,
            "csrf_token": csrf or "",
            "mode": "register" if mode == "register" else "login",
            "account_type": "customer" if type == "customer" else "business",
            "google_client_id": settings.GOOGLE_CLIENT_ID,
            "google_oauth_enabled": bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET),
            "oauth_error": request.query_params.get("oauth_error", ""),
            "total_skus": len(products),
            "low_stock_count": analytics.low_stock_count,
            "total_retail": analytics.total_retail_value,
            "currency_symbol": currency_symbol,
            "preview_products": products[:4],
        },
    )


@router.get("/login", response_class=HTMLResponse)
def login_page(
    request: Request,
    type: str = Query(default="business"),
    switch: bool = Query(default=False),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, _ = auth
    requested_customer = type == "customer"
    if user is not None and not switch:
        is_cust_user = user.role == UserRole.CUSTOMER
        if requested_customer == is_cust_user:
            return RedirectResponse(
                url="/portal" if is_cust_user else "/dashboard",
                status_code=302,
            )
    return templates.TemplateResponse(
        request=request,
        name="auth_split.html",
        context={
            "request": request,
            "app_name": get_settings().APP_NAME,
            "mode": "login",
            "account_type": "customer" if requested_customer else "business",
            "google_client_id": get_settings().GOOGLE_CLIENT_ID,
            "google_oauth_enabled": bool(get_settings().GOOGLE_CLIENT_ID and get_settings().GOOGLE_CLIENT_SECRET),
            "oauth_error": request.query_params.get("oauth_error", ""),
        },
    )


@router.get("/register", response_class=HTMLResponse)
def register_page(
    request: Request,
    type: str = Query(default="business"),
    switch: bool = Query(default=False),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, _ = auth
    requested_customer = type == "customer"
    if user is not None and not switch:
        is_cust_user = user.role == UserRole.CUSTOMER
        if requested_customer == is_cust_user:
            return RedirectResponse(
                url="/portal" if is_cust_user else "/dashboard",
                status_code=302,
            )
    return templates.TemplateResponse(
        request=request,
        name="auth_split.html",
        context={
            "request": request,
            "app_name": get_settings().APP_NAME,
            "mode": "register",
            "account_type": "customer" if requested_customer else "business",
            "google_client_id": get_settings().GOOGLE_CLIENT_ID,
            "google_oauth_enabled": bool(get_settings().GOOGLE_CLIENT_ID and get_settings().GOOGLE_CLIENT_SECRET),
            "oauth_error": request.query_params.get("oauth_error", ""),
        },
    )


@router.get("/portal", response_class=HTMLResponse)
def customer_portal_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    """Customer storefront & order tracking portal."""
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login?type=customer", status_code=302)
    products = inventory_service.list_products(db, include_inactive=False)
    categories = inventory_service.list_categories(db)
    my_orders = list(
        db.scalars(
            select(SalesOrder)
            .options(joinedload(SalesOrder.items).joinedload(SalesOrderItem.product))
            .where(SalesOrder.created_by_id == user.id)
            .order_by(SalesOrder.created_at.desc())
        ).unique().all()
    )
    ctx = _base_context(request, db, user, csrf, "portal", [("Customer Portal", None)])
    ctx.update({"products": products, "categories": categories, "my_orders": my_orders})
    return templates.TemplateResponse(request=request, name="portal.html", context=ctx)


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        return RedirectResponse(url="/portal", status_code=302)
    analytics = reporting_service.get_dashboard_analytics(db, timeframe="6M")
    recent_movements = inventory_service.list_stock_movements(db, limit=8)
    all_products = inventory_service.list_products(db, include_inactive=False, organization_id=get_tenant_org_id(user))
    containment_products = [
        p for p in all_products
        if (getattr(p, "storage_requirement", "Standard Shelf") or "Standard Shelf") != "Standard Shelf"
        or p.current_stock <= p.reorder_point
    ][:6]
    ctx = _base_context(request, db, user, csrf, "dashboard", [("Dashboard Overview", None)])
    ctx.update(
        {
            "analytics": analytics,
            "recent_movements": recent_movements,
            "containment_products": containment_products,
        }
    )
    return templates.TemplateResponse(request=request, name="dashboard.html", context=ctx)


@router.get("/inventory", response_class=HTMLResponse)
def inventory_page(
    request: Request,
    search: str | None = Query(default=None),
    category: str | None = Query(default=None),
    storage_requirement: str | None = Query(default=None),
    low_stock: bool = Query(default=False),
    open_modal: str = Query(default="", alias="open"),
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    products = inventory_service.list_products(
        db,
        search=search,
        category=category or None,
        low_stock_only=low_stock,
        include_inactive=True,
    )
    if storage_requirement:
        products = [
            p for p in products
            if (getattr(p, "storage_requirement", "Standard Shelf") or "Standard Shelf") == storage_requirement
        ]
    suppliers = supplier_service.list_suppliers(db, active_only=True)
    categories = inventory_service.list_categories(db)
    sub_categories = sorted({p.sub_category for p in products})
    warehouses = sorted({p.warehouse_bin for p in products})
    storage_requirements = [
        "Standard Shelf",
        "Anchored Containment",
        "Magnetic Shielded Cell",
        "Climate Controlled",
    ]
    settings_map = system_service.get_settings_map(db)

    committed_by_pid: dict[int, int] = defaultdict(int)
    draft_so_items = db.scalars(
        select(SalesOrderItem)
        .join(SalesOrder)
        .where(SalesOrder.status == SalesOrderStatus.DRAFT)
    ).all()
    for item in draft_so_items:
        committed_by_pid[item.product_id] += item.quantity

    moves_by_pid: dict[int, int] = dict(
        db.execute(
            select(StockMovement.product_id, func.count(StockMovement.id)).group_by(StockMovement.product_id)
        ).all()
    )

    ctx = _base_context(request, db, user, csrf, "inventory", [("Inventory Catalog", None)])
    ctx.update(
        {
            "products": products,
            "suppliers": suppliers,
            "categories": categories,
            "sub_categories": sub_categories,
            "warehouses": warehouses,
            "committed_by_pid": dict(committed_by_pid),
            "moves_by_pid": moves_by_pid,
            "search": search or "",
            "selected_category": category or "",
            "selected_storage": storage_requirement or "",
            "storage_requirements": storage_requirements,
            "weight_unit": settings_map.get("weight_unit", "kg"),
            "low_stock_only": low_stock,
            "open_modal": open_modal,
            "movement_types": [m.value for m in MovementType],
        }
    )
    return templates.TemplateResponse(request=request, name="inventory.html", context=ctx)


@router.get("/movements", response_class=HTMLResponse)
def movements_page(
    request: Request,
    product_id: int | None = Query(default=None),
    movement_type: MovementType | None = Query(default=None),
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    org_id = get_tenant_org_id(user)
    movements = inventory_service.list_stock_movements(
        db, product_id=product_id, movement_type=movement_type, limit=300
    )
    products = inventory_service.list_products(db, include_inactive=True)
    transfers = enterprise_service.list_transfers(db, organization_id=org_id)
    po_map = {po.id: po.po_number for po in db.scalars(select(PurchaseOrder)).all()}
    so_map = {so.id: so.so_number for so in db.scalars(select(SalesOrder)).all()}

    ctx = _base_context(request, db, user, csrf, "movements", [("Stock Transactions", None)])
    ctx.update(
        {
            "movements": movements,
            "transfers": transfers,
            "products": products,
            "po_map": po_map,
            "so_map": so_map,
            "selected_product_id": product_id,
            "selected_movement_type": movement_type.value if movement_type else "",
            "movement_types": [m.value for m in MovementType],
        }
    )
    return templates.TemplateResponse(request=request, name="movements.html", context=ctx)


@router.get("/locations", response_class=HTMLResponse)
def locations_alias():
    return RedirectResponse(url="/warehouses", status_code=302)


@router.get("/purchasing", response_class=HTMLResponse)
def purchasing_alias():
    return RedirectResponse(url="/orders?tab=purchase", status_code=302)


@router.get("/suppliers", response_class=HTMLResponse)
def suppliers_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    suppliers = supplier_service.list_suppliers(db)
    ctx = _base_context(request, db, user, csrf, "suppliers", [("Suppliers & Vendors", None)])
    ctx["suppliers"] = suppliers
    return templates.TemplateResponse(request=request, name="suppliers.html", context=ctx)


@router.get("/orders", response_class=HTMLResponse)
def orders_page(
    request: Request,
    tab: str = Query(default="purchase"),
    open_modal: str = Query(default="", alias="open"),
    reorder_product: int | None = Query(default=None),
    reorder_products: str | None = Query(default=None),
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    purchase_orders = order_service.list_purchase_orders(db)
    sales_orders = order_service.list_sales_orders(db)
    products = inventory_service.list_products(db, include_inactive=False)
    suppliers = supplier_service.list_suppliers(db, active_only=True)

    open_po_statuses = {
        PurchaseOrderStatus.DRAFT,
        PurchaseOrderStatus.ORDERED,
        PurchaseOrderStatus.PARTIALLY_RECEIVED,
    }
    open_pos = [po for po in purchase_orders if po.status in open_po_statuses]
    pending_po_value = sum((po.total_amount for po in open_pos), Decimal("0.00"))
    so_to_dispatch = [
        so for so in sales_orders if so.status in {SalesOrderStatus.DRAFT, SalesOrderStatus.PROCESSING}
    ]
    delivered_revenue = sum(
        (so.total_amount for so in sales_orders if so.status == SalesOrderStatus.DELIVERED),
        Decimal("0.00"),
    )

    reorder_ids: list[int] = []
    if reorder_product is not None:
        reorder_ids.append(reorder_product)
    if reorder_products:
        for part in reorder_products.split(","):
            if part.strip().isdigit():
                val = int(part.strip())
                if val not in reorder_ids:
                    reorder_ids.append(val)

    ctx = _base_context(request, db, user, csrf, "orders", [("Orders & Bills", None)])
    ctx.update(
        {
            "tab": tab,
            "open_modal": open_modal,
            "purchase_orders": purchase_orders,
            "sales_orders": sales_orders,
            "products": products,
            "suppliers": suppliers,
            "reorder_product_ids": reorder_ids,
            "open_pos_count": len(open_pos),
            "pending_po_value": pending_po_value,
            "so_to_dispatch_count": len(so_to_dispatch),
            "delivered_revenue": delivered_revenue,
        }
    )
    return templates.TemplateResponse(request=request, name="orders.html", context=ctx)


@router.get("/orders/sales/{so_id}/bill", response_class=HTMLResponse)
def sales_order_bill(
    so_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    so = order_service.get_sales_order(db, so_id)
    if user.role == UserRole.CUSTOMER and so.created_by_id != user.id:
        raise HTTPException(status_code=403, detail="You can only view your own invoices.")
    ctx = _base_context(request, db, user, csrf, "orders", [("Orders", "/orders?tab=sales"), (f"Tax Invoice {so.so_number}", None)])

    lines = []
    subtotal = Decimal("0.00")
    total_tax = Decimal("0.00")
    for item in so.items:
        prod = item.product
        taxable = item.unit_price * item.quantity
        gst_pct = prod.gst_rate if prod else Decimal("18.00")
        tax_amt = (taxable * gst_pct / Decimal("100.00")).quantize(Decimal("0.01"))
        line_total = taxable + tax_amt
        subtotal += taxable
        total_tax += tax_amt
        lines.append(
            {
                "sku": prod.sku if prod else f"#{item.product_id}",
                "name": prod.name if prod else "Product",
                "hsn": prod.hsn_code if prod else "84710000",
                "batch": prod.batch_number if prod else "BATCH-01",
                "qty": item.quantity,
                "unit_price": item.unit_price,
                "taxable": taxable,
                "gst_pct": gst_pct,
                "tax_amt": tax_amt,
                "line_total": line_total,
            }
        )

    ctx.update(
        {
            "bill_kind": "TAX INVOICE",
            "doc_number": so.so_number,
            "doc_date": so.created_at.strftime("%d %b %Y"),
            "status": so.status.value,
            "party_label": "Bill To / Customer",
            "party_name": so.customer_name,
            "party_email": so.customer_email or "—",
            "party_address": so.shipping_address or "Registered Delivery Address",
            "lines": lines,
            "subtotal": subtotal,
            "cgst": (total_tax / Decimal("2")).quantize(Decimal("0.01")),
            "sgst": (total_tax / Decimal("2")).quantize(Decimal("0.01")),
            "total_tax": total_tax,
            "grand_total": subtotal + total_tax,
            "notes": so.notes,
        }
    )
    return templates.TemplateResponse(request=request, name="bill.html", context=ctx)


@router.get("/orders/purchase/{po_id}/bill", response_class=HTMLResponse)
def purchase_order_bill(
    po_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    po = order_service.get_purchase_order(db, po_id)
    ctx = _base_context(request, db, user, csrf, "orders", [("Orders", "/orders?tab=purchase"), (f"Vendor PO {po.po_number}", None)])

    lines = []
    subtotal = Decimal("0.00")
    total_tax = Decimal("0.00")
    for item in po.items:
        prod = item.product
        taxable = item.unit_cost * item.quantity_ordered
        gst_pct = prod.gst_rate if prod else Decimal("18.00")
        tax_amt = (taxable * gst_pct / Decimal("100.00")).quantize(Decimal("0.01"))
        line_total = taxable + tax_amt
        subtotal += taxable
        total_tax += tax_amt
        lines.append(
            {
                "sku": prod.sku if prod else f"#{item.product_id}",
                "name": prod.name if prod else "Product",
                "hsn": prod.hsn_code if prod else "84710000",
                "batch": prod.batch_number if prod else "BATCH-01",
                "qty": item.quantity_ordered,
                "unit_price": item.unit_cost,
                "taxable": taxable,
                "gst_pct": gst_pct,
                "tax_amt": tax_amt,
                "line_total": line_total,
            }
        )

    ctx.update(
        {
            "bill_kind": "PURCHASE ORDER / VENDOR BILL",
            "doc_number": po.po_number,
            "doc_date": po.created_at.strftime("%d %b %Y"),
            "status": po.status.value,
            "party_label": "Vendor / Supplier",
            "party_name": po.supplier.vendor_name if po.supplier else f"Supplier #{po.supplier_id}",
            "party_email": po.supplier.email if po.supplier else "—",
            "party_address": po.supplier.address if po.supplier else "—",
            "lines": lines,
            "subtotal": subtotal,
            "cgst": (total_tax / Decimal("2")).quantize(Decimal("0.01")),
            "sgst": (total_tax / Decimal("2")).quantize(Decimal("0.01")),
            "total_tax": total_tax,
            "grand_total": subtotal + total_tax,
            "notes": po.notes,
        }
    )
    return templates.TemplateResponse(request=request, name="bill.html", context=ctx)


@router.get("/reports", response_class=HTMLResponse)
def reports_page(
    request: Request,
    category: str | None = Query(default=None),
    item_type: str | None = Query(default=None),
    warehouse: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    dataset = reporting_service.build_inventory_report_dataset(
        db,
        category=category or None,
        item_type=item_type or None,
        warehouse=warehouse or None,
        days=days,
        actor=user,
    )
    enterprise_data = reporting_service.build_enterprise_analytics_suite(
        db,
        organization_id=get_tenant_org_id(user),
        days=days,
    )
    all_active = inventory_service.list_products(db, include_inactive=False, organization_id=get_tenant_org_id(user))
    categories = inventory_service.list_categories(db, organization_id=get_tenant_org_id(user))
    sub_categories = sorted({p.sub_category for p in all_active})
    warehouses = sorted({p.warehouse_bin for p in all_active})
    ctx = _base_context(request, db, user, csrf, "reports", [("Reports & Export Studio", None)])
    ctx.update(
        {
            "report": dataset,
            "enterprise": enterprise_data,
            "categories": categories,
            "sub_categories": sub_categories,
            "warehouses": warehouses,
            "selected_category": category or "",
            "selected_item_type": item_type or "",
            "selected_warehouse": warehouse or "",
            "selected_days": days,
        }
    )
    return templates.TemplateResponse(request=request, name="reports.html", context=ctx)


@router.get("/warehouses", response_class=HTMLResponse)
def warehouses_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    org_id = get_tenant_org_id(user)
    whs = enterprise_service.list_warehouses(db, organization_id=org_id)
    stocks = enterprise_service.list_warehouse_stocks(db, organization_id=org_id)
    transfers = enterprise_service.list_transfers(db, organization_id=org_id)
    prods = inventory_service.list_products(db, include_inactive=False, organization_id=org_id)
    managers = [u for u in auth_service.list_users(db, organization_id=org_id) if u.role in MANAGER_AND_ABOVE_ROLES]
    ctx = _base_context(request, db, user, csrf, "warehouses", [("Multi-Warehouse & Transfers", None)])
    ctx.update(
        {
            "warehouses": whs,
            "warehouse_stocks": stocks,
            "transfers": transfers,
            "products": prods,
            "managers": managers,
            "products_json": [{"id": p.id, "sku": p.sku, "name": p.name, "current_stock": p.current_stock} for p in prods],
            "allocs_json": [
                {
                    "warehouse_code": ws.warehouse.code,
                    "sku": ws.product.sku,
                    "bin_location": ws.bin_location,
                    "quantity": ws.quantity,
                }
                for ws in stocks
            ],
        }
    )
    return templates.TemplateResponse(request=request, name="warehouses.html", context=ctx)


@router.get("/inventory/labels", response_class=HTMLResponse)
def inventory_labels_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    prods = inventory_service.list_products(db, include_inactive=False, organization_id=get_tenant_org_id(user))
    ctx = _base_context(request, db, user, csrf, "inventory", [("Inventory Catalog", "/inventory"), ("QR & Barcode Labels", None)])
    ctx["products"] = prods
    return templates.TemplateResponse(request=request, name="labels.html", context=ctx)


@router.get("/support", response_class=HTMLResponse)
def support_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/help", status_code=302)
    tickets = enterprise_service.list_support_tickets(db, user)
    ctx = _base_context(request, db, user, csrf, "support", [("Help Center & Support", None)])
    ctx["tickets"] = tickets
    return templates.TemplateResponse(request=request, name="support.html", context=ctx)


@router.get("/brochure", response_class=HTMLResponse)
def brochure_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    """Printable product brochure & catalog sheet (accessible both publicly and inside workspace)."""
    user, csrf = auth
    products = inventory_service.list_products(db, include_inactive=False)
    settings_map = system_service.get_settings_map(db)
    currency_code = settings_map.get("default_currency", "INR").upper()
    currency_symbol = CURRENCY_SYMBOLS.get(currency_code, "₹")

    return templates.TemplateResponse(
        request=request,
        name="brochure.html",
        context={
            "request": request,
            "app_name": get_settings().APP_NAME,
            "company_name": settings_map.get("company_name", "ZenoStock Logistics Pvt. Ltd."),
            "company_gstin": settings_map.get("company_gstin", "24AABCU9603R1ZM"),
            "user": user,
            "csrf_token": csrf or "",
            "products": products,
            "currency_code": currency_code,
            "currency_symbol": currency_symbol,
        },
    )


@router.get("/admin", response_class=HTMLResponse)
def admin_page(
    request: Request,
    db: Session = Depends(get_db),
    auth: tuple[User | None, str | None] = Depends(get_optional_user),
):
    user, csrf = auth
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role == UserRole.CUSTOMER:
        raise HTTPException(status_code=403, detail="Business workspace access required.")
    if user.role not in PRIVILEGED_ADMIN_ROLES:
        raise HTTPException(status_code=403, detail="Administrator access required.")
    org_id = get_tenant_org_id(user)
    users = auth_service.list_users(db, organization_id=org_id)
    settings_rows = system_service.list_settings(db)
    settings_map = {s.key: s.value for s in settings_rows}
    audit_logs = system_service.list_audit_logs(db, limit=250)
    org_overview = enterprise_service.get_organization_overview(db, org_id)

    db_products = list(db.scalars(select(Product).order_by(Product.id.desc()).limit(25)).all())
    db_warehouses = list(db.scalars(select(Warehouse).order_by(Warehouse.id.asc()).limit(25)).all())
    db_suppliers = list(db.scalars(select(Supplier).order_by(Supplier.id.asc()).limit(25)).all())
    db_pos = list(db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc()).limit(20)).all())
    db_sos = list(db.scalars(select(SalesOrder).order_by(SalesOrder.id.desc()).limit(20)).all())
    db_tables_preview = [
        {
            "key": "products",
            "label": "Products",
            "count": db.scalar(select(func.count(Product.id))) or 0,
            "columns": ["ID", "SKU", "Name", "Category", "Stock", "Weight", "Storage", "Price"],
            "rows": [
                [
                    p.id,
                    p.sku,
                    p.name,
                    p.category,
                    p.current_stock,
                    f"{p.weight_kg} kg",
                    getattr(p, "storage_requirement", "Standard Shelf"),
                    str(p.unit_price),
                ]
                for p in db_products
            ],
        },
        {
            "key": "users",
            "label": "Users",
            "count": db.scalar(select(func.count(User.id))) or 0,
            "columns": ["ID", "Username", "Full Name", "Role", "Email", "Verified", "Active"],
            "rows": [
                [u.id, u.username, u.full_name, u.role.value, u.email, "Yes" if getattr(u, "email_verified", True) else "Pending", "Yes" if u.is_active else "No"]
                for u in users
            ],
        },
        {
            "key": "warehouses",
            "label": "Warehouses",
            "count": db.scalar(select(func.count(Warehouse.id))) or 0,
            "columns": ["ID", "Code", "Name", "City", "Zone Type", "Capacity"],
            "rows": [
                [w.id, w.code, w.name, w.city, getattr(w, "zone_type", "Standard Shelves"), getattr(w, "capacity_units", 1000)]
                for w in db_warehouses
            ],
        },
        {
            "key": "suppliers",
            "label": "Suppliers",
            "count": db.scalar(select(func.count(Supplier.id))) or 0,
            "columns": ["ID", "Vendor Name", "Contact", "Phone", "Terms"],
            "rows": [
                [s.id, s.vendor_name, s.contact_person, s.phone, s.payment_terms]
                for s in db_suppliers
            ],
        },
        {
            "key": "purchase_orders",
            "label": "Purchase Orders",
            "count": db.scalar(select(func.count(PurchaseOrder.id))) or 0,
            "columns": ["ID", "PO Number", "Status", "Total Amount", "Created At"],
            "rows": [
                [po.id, po.po_number, po.status.value, str(po.total_amount), po.created_at.strftime("%Y-%m-%d")]
                for po in db_pos
            ],
        },
        {
            "key": "sales_orders",
            "label": "Sales Orders",
            "count": db.scalar(select(func.count(SalesOrder.id))) or 0,
            "columns": ["ID", "SO Number", "Customer", "Status", "Total Amount"],
            "rows": [
                [so.id, so.so_number, so.customer_name, so.status.value, str(so.total_amount)]
                for so in db_sos
            ],
        },
        {
            "key": "system_settings",
            "label": "System Settings",
            "count": len(settings_rows),
            "columns": ["Key", "Value", "Description"],
            "rows": [[s.key, s.value, s.description] for s in settings_rows],
        },
    ]

    ctx = _base_context(request, db, user, csrf, "admin", [("System Administration", None)])
    ctx.update(
        {
            "users": users,
            "roles": [r.value for r in UserRole],
            "settings_rows": settings_rows,
            "settings_map": settings_map,
            "audit_logs": audit_logs,
            "org": org_overview,
            "db_tables_preview": db_tables_preview,
        }
    )
    return templates.TemplateResponse(request=request, name="admin.html", context=ctx)


# ---------- Public Trust, Legal, Documentation & SEO Routes ----------

@router.get("/about", response_class=HTMLResponse)
def public_about(request: Request, auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    return templates.TemplateResponse(request=request, name="public_info.html", context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "about"})


@router.get("/platform", response_class=HTMLResponse)
def public_platform(request: Request, db: Session = Depends(get_db), auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    products = inventory_service.list_products(db, include_inactive=False)
    return templates.TemplateResponse(
        request=request,
        name="public_info.html",
        context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "platform", "total_skus": len(products)},
    )


@router.get("/qr-tracking", response_class=HTMLResponse)
def public_qr_tracking(request: Request, db: Session = Depends(get_db), auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    products = inventory_service.list_products(db, include_inactive=False)[:6]
    return templates.TemplateResponse(
        request=request,
        name="public_info.html",
        context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "qr-tracking", "preview_products": products},
    )


@router.get("/multi-warehouse", response_class=HTMLResponse)
def public_multi_warehouse(request: Request, db: Session = Depends(get_db), auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    warehouses = list(db.scalars(select(Warehouse).order_by(Warehouse.id.asc())).all())
    return templates.TemplateResponse(
        request=request,
        name="public_info.html",
        context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "multi-warehouse", "warehouses": warehouses},
    )


@router.get("/features", response_class=HTMLResponse)
def public_features(request: Request, auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    return templates.TemplateResponse(request=request, name="public_info.html", context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "features"})


@router.get("/security", response_class=HTMLResponse)
def public_security(request: Request, auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    return templates.TemplateResponse(request=request, name="public_info.html", context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "security"})


@router.get("/help", response_class=HTMLResponse)
def public_help(request: Request, auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    return templates.TemplateResponse(request=request, name="public_info.html", context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "help"})


@router.get("/privacy", response_class=HTMLResponse)
def public_privacy(request: Request, auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    return templates.TemplateResponse(request=request, name="public_info.html", context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "privacy"})


@router.get("/terms", response_class=HTMLResponse)
def public_terms(request: Request, auth: tuple[User | None, str | None] = Depends(get_optional_user)):
    user, _ = auth
    return templates.TemplateResponse(request=request, name="public_info.html", context={"request": request, "app_name": get_settings().APP_NAME, "user": user, "page_key": "terms"})


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt(request: Request) -> str:
    base_url = str(request.base_url).rstrip("/")
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /dashboard\n"
        "Disallow: /inventory\n"
        "Disallow: /warehouses\n"
        "Disallow: /movements\n"
        "Disallow: /suppliers\n"
        "Disallow: /orders\n"
        "Disallow: /reports\n"
        "Disallow: /admin\n"
        "Disallow: /portal\n"
        "Disallow: /support\n"
        "Disallow: /api/\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )


@router.get("/sitemap.xml")
def sitemap_xml(request: Request) -> Response:
    base_url = str(request.base_url).rstrip("/")
    public_paths = ["/", "/platform", "/qr-tracking", "/multi-warehouse", "/features", "/about", "/security", "/help", "/brochure", "/privacy", "/terms", "/login", "/register"]
    urls = "\n".join(f"  <url><loc>{base_url}{p}</loc></url>" for p in public_paths)
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}\n</urlset>\n'
    return Response(content=xml, media_type="application/xml")


# ---------- Progressive Web App (Manifest, Service Worker, Offline Fallback) ----------


@router.get("/manifest.webmanifest")
def pwa_manifest() -> JSONResponse:
    manifest = {
        "name": "ZenoStock IMS — Smart Inventory. Complete Control.",
        "short_name": "ZenoStock",
        "description": "Multi-warehouse inventory control, QR tracking, GST invoicing, and analytics.",
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#FFFFFF",
        "theme_color": "#111214",
        "categories": ["business", "productivity"],
        "icons": [
            {
                "src": "/static/images/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/static/images/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/static/images/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
            {
                "src": "/static/images/favicon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
            },
        ],
        "shortcuts": [
            {"name": "Dashboard", "short_name": "Dashboard", "url": "/dashboard"},
            {"name": "Product Catalog", "short_name": "Catalog", "url": "/inventory"},
            {"name": "Stock Transactions", "short_name": "Stock", "url": "/movements"},
            {"name": "Sign In", "short_name": "Sign In", "url": "/login"},
        ],
    }
    return JSONResponse(
        content=manifest,
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/sw.js")
def pwa_service_worker() -> Response:
    sw_source = """const CACHE_NAME = "zenostock-static-v2";
const CDN_HOSTS = new Set([
  "cdn.tailwindcss.com",
  "unpkg.com",
  "cdn.jsdelivr.net",
  "fonts.googleapis.com",
  "fonts.gstatic.com"
]);
const PRECACHE_URLS = [
  "/offline",
  "/manifest.webmanifest",
  "/static/js/app.js",
  "/static/js/pwa.js",
  "/static/images/favicon.svg",
  "/static/images/icon-192.png",
  "/static/images/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_URLS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);

  // Cache-first with background refresh for external static CDN assets (Tailwind, Lucide, Chart.js, Fonts)
  if (url.origin !== self.location.origin) {
    if (CDN_HOSTS.has(url.hostname)) {
      event.respondWith(
        caches.match(req).then((cached) => {
          const net = fetch(req).then((res) => {
            if (res && (res.status === 200 || res.type === "opaque")) {
              const copy = res.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
            }
            return res;
          }).catch(() => cached);
          return cached || net;
        })
      );
    }
    return;
  }

  // Never cache API endpoints, auth callbacks, or authenticated workspace HTML
  if (url.pathname.startsWith("/api/")) return;

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(() => caches.match("/offline"))
    );
    return;
  }

  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest") {
    event.respondWith(
      caches.match(req).then((cached) => {
        const networkFetch = fetch(req)
          .then((res) => {
            if (res && res.status === 200) {
              const copy = res.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
            }
            return res;
          })
          .catch(() => cached);
        return cached || networkFetch;
      })
    );
  }
});
"""
    return Response(
        content=sw_source,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@router.get("/offline", response_class=HTMLResponse)
def pwa_offline_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="offline.html",
        context={"request": request, "app_name": get_settings().APP_NAME},
    )
