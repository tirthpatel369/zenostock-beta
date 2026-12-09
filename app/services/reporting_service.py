"""Dashboard KPI aggregation, Chart.js datasets, and multi-tab styled Excel/PDF report engine."""

import io
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.order import PurchaseOrder, PurchaseOrderStatus, SalesOrder, SalesOrderStatus
from app.models.product import MovementType, Product, StockMovement
from app.models.user import User
from app.schemas.dashboard import (
    CategoryDistributionPoint,
    DashboardAnalyticsOut,
    LowStockItemSummary,
    MonthlyCashflowPoint,
)
from app.services import system_service


def _month_keys_last_n(n: int = 6) -> list[tuple[int, int, str]]:
    now = datetime.now(timezone.utc)
    year = now.year
    month = now.month
    keys: list[tuple[int, int, str]] = []
    for _ in range(n):
        label = datetime(year, month, 1, tzinfo=timezone.utc).strftime("%b %Y")
        keys.append((year, month, label))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    keys.reverse()
    return keys


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _build_cashflow_series(
    sales_orders: list[SalesOrder],
    purchase_orders: list[PurchaseOrder],
    timeframe: Literal["30D", "6M", "1Y"],
) -> list[MonthlyCashflowPoint]:
    now = datetime.now(timezone.utc)

    if timeframe == "30D":
        buckets: list[tuple[datetime, datetime, str]] = []
        for idx in range(5):
            start = now - timedelta(days=30 - idx * 6)
            end = now - timedelta(days=30 - (idx + 1) * 6)
            label = f"{start.strftime('%b %d')}–{end.strftime('%d')}"
            buckets.append((start, end, label))

        series: list[MonthlyCashflowPoint] = []
        for start, end, label in buckets:
            sales_sum = sum(
                (
                    so.total_amount
                    for so in sales_orders
                    if start <= _ensure_aware(so.processed_at or so.created_at) <= end
                ),
                Decimal("0.00"),
            )
            exp_sum = sum(
                (
                    po.total_amount
                    for po in purchase_orders
                    if start <= _ensure_aware(po.ordered_at or po.created_at) <= end
                ),
                Decimal("0.00"),
            )
            series.append(
                MonthlyCashflowPoint(
                    month=label,
                    sales_revenue=sales_sum,
                    purchase_expenditure=exp_sum,
                )
            )
        return series

    months_count = 12 if timeframe == "1Y" else 6
    month_keys = _month_keys_last_n(months_count)
    sales_by_month: dict[tuple[int, int], Decimal] = defaultdict(lambda: Decimal("0.00"))
    exp_by_month: dict[tuple[int, int], Decimal] = defaultdict(lambda: Decimal("0.00"))

    for so in sales_orders:
        ts = so.processed_at or so.created_at
        sales_by_month[(ts.year, ts.month)] += so.total_amount

    for po in purchase_orders:
        ts = po.ordered_at or po.created_at
        exp_by_month[(ts.year, ts.month)] += po.total_amount

    return [
        MonthlyCashflowPoint(
            month=label,
            sales_revenue=sales_by_month[(yr, mo)],
            purchase_expenditure=exp_by_month[(yr, mo)],
        )
        for yr, mo, label in month_keys
    ]


def get_dashboard_analytics(
    db: Session,
    timeframe: Literal["30D", "6M", "1Y"] = "6M",
) -> DashboardAnalyticsOut:
    """Compute inventory valuation, low-stock flags, turnover rate, and chart series."""
    products = list(
        db.scalars(
            select(Product)
            .options(joinedload(Product.primary_supplier))
            .where(Product.is_active.is_(True))
            .order_by(Product.current_stock.asc())
        ).all()
    )

    total_cost_value = Decimal("0.00")
    total_retail_value = Decimal("0.00")
    low_stock_items: list[LowStockItemSummary] = []
    cat_agg: dict[str, dict[str, Decimal | int]] = defaultdict(
        lambda: {"units": 0, "cost": Decimal("0.00"), "retail": Decimal("0.00")}
    )

    for p in products:
        cost_val = p.cost_price * p.current_stock
        retail_val = p.unit_price * p.current_stock
        total_cost_value += cost_val
        total_retail_value += retail_val

        bucket = cat_agg[p.category]
        bucket["units"] = int(bucket["units"]) + p.current_stock
        bucket["cost"] = Decimal(bucket["cost"]) + cost_val
        bucket["retail"] = Decimal(bucket["retail"]) + retail_val

        if p.current_stock <= p.reorder_point:
            low_stock_items.append(
                LowStockItemSummary(
                    id=p.id,
                    sku=p.sku,
                    name=p.name,
                    category=p.category,
                    current_stock=p.current_stock,
                    reorder_point=p.reorder_point,
                    primary_supplier_id=p.primary_supplier_id,
                    primary_supplier_name=p.primary_supplier.vendor_name if p.primary_supplier else None,
                )
            )

    thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    outbound_movements = list(
        db.scalars(
            select(StockMovement)
            .options(joinedload(StockMovement.product))
            .where(
                StockMovement.movement_type == MovementType.OUTBOUND,
                StockMovement.created_at >= thirty_days_ago,
            )
        ).all()
    )
    todays_transfers = sum(
        1 for m in db.scalars(select(StockMovement).where(StockMovement.created_at >= today_start)).all()
    )
    monthly_cogs = sum(
        (m.product.cost_price * m.quantity for m in outbound_movements if m.product is not None),
        Decimal("0.00"),
    )
    if total_cost_value > Decimal("0.00"):
        turnover_rate = round(float(monthly_cogs / total_cost_value) * 100.0, 2)
    else:
        turnover_rate = 0.0

    sales_orders = list(
        db.scalars(
            select(SalesOrder).where(
                SalesOrder.status.in_(
                    [SalesOrderStatus.PROCESSING, SalesOrderStatus.SHIPPED, SalesOrderStatus.DELIVERED]
                )
            )
        ).all()
    )
    purchase_orders = list(
        db.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.status.in_(
                    [
                        PurchaseOrderStatus.ORDERED,
                        PurchaseOrderStatus.PARTIALLY_RECEIVED,
                        PurchaseOrderStatus.RECEIVED,
                    ]
                )
            )
        ).all()
    )

    open_receipts_count = sum(
        1 for po in purchase_orders if po.status in (PurchaseOrderStatus.ORDERED, PurchaseOrderStatus.PARTIALLY_RECEIVED)
    )
    all_draft_or_proc_so = list(
        db.scalars(
            select(SalesOrder)
            .options(joinedload(SalesOrder.items))
            .where(SalesOrder.status.in_([SalesOrderStatus.DRAFT, SalesOrderStatus.PROCESSING]))
        ).unique().all()
    )
    orders_to_pack_count = len(all_draft_or_proc_so)
    committed_units = sum(
        item.quantity
        for so in all_draft_or_proc_so
        if so.status == SalesOrderStatus.PROCESSING
        for item in so.items
    )

    monthly_series = _build_cashflow_series(sales_orders, purchase_orders, timeframe)

    category_distribution = [
        CategoryDistributionPoint(
            category=cat,
            total_units=int(vals["units"]),
            cost_value=Decimal(vals["cost"]),
            retail_value=Decimal(vals["retail"]),
        )
        for cat, vals in sorted(cat_agg.items(), key=lambda item: item[0].lower())
    ]

    return DashboardAnalyticsOut(
        total_cost_value=total_cost_value,
        total_retail_value=total_retail_value,
        total_active_skus=len(products),
        low_stock_count=len(low_stock_items),
        monthly_turnover_rate=turnover_rate,
        open_receipts_count=open_receipts_count,
        orders_to_pack_count=orders_to_pack_count,
        committed_units=committed_units,
        todays_transfers=todays_transfers,
        timeframe=timeframe,
        monthly_sales_vs_expenditure=monthly_series,
        stock_by_category=category_distribution,
        low_stock_items=low_stock_items,
    )


def build_inventory_report_dataset(
    db: Session,
    *,
    category: str | None = None,
    item_type: str | None = None,
    warehouse: str | None = None,
    days: int = 30,
    actor: User | None = None,
) -> dict[str, Any]:
    """Assemble granular inventory, movement opening/inward/outward, GST, and category pivot data."""
    settings_map = system_service.get_settings_map(db)
    company_name = settings_map.get("company_name", "ZenoStock Logistics Pvt. Ltd.")
    gstin = settings_map.get("company_gstin", "24AABCU9603R1ZM")
    currency_code = settings_map.get("default_currency", "INR").upper()
    currency_sym = {"USD": "$", "INR": "₹", "EUR": "€", "GBP": "£"}.get(currency_code, "₹")

    stmt = (
        select(Product)
        .options(joinedload(Product.primary_supplier))
        .where(Product.is_active.is_(True))
        .order_by(Product.category.asc(), Product.sub_category.asc(), Product.sku.asc())
    )
    if category:
        stmt = stmt.where(Product.category == category)
    if item_type:
        stmt = stmt.where(Product.sub_category == item_type)
    if warehouse:
        stmt = stmt.where(Product.warehouse_bin.ilike(f"%{warehouse.strip()}%"))

    products = list(db.scalars(stmt).all())

    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    movements = list(
        db.scalars(
            select(StockMovement).where(StockMovement.created_at >= since)
        ).all()
    )
    inward_by_pid: dict[int, int] = defaultdict(int)
    outward_by_pid: dict[int, int] = defaultdict(int)
    for m in movements:
        if m.quantity_delta > 0:
            inward_by_pid[m.product_id] += m.quantity_delta
        elif m.quantity_delta < 0:
            outward_by_pid[m.product_id] += abs(m.quantity_delta)

    records: list[dict[str, Any]] = []
    pivot: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {"skus": 0, "units": 0, "valuation": 0.0}
    )

    for p in products:
        inward = inward_by_pid[p.id]
        outward = outward_by_pid[p.id]
        closing = p.current_stock
        opening = max(0, closing - inward + outward)
        unit_cost = float(p.cost_price)
        unit_price = float(p.unit_price)
        gst_pct = float(p.gst_rate)
        valuation = round(closing * unit_cost, 2)
        status = p.stock_status

        records.append(
            {
                "id": p.id,
                "sku": p.sku,
                "name": p.name,
                "category": p.category,
                "sub_category": p.sub_category,
                "hsn_code": p.hsn_code,
                "batch_number": p.batch_number,
                "warehouse_bin": p.warehouse_bin,
                "opening_stock": opening,
                "inward": inward,
                "outward": outward,
                "closing_stock": closing,
                "unit_cost": unit_cost,
                "unit_price": unit_price,
                "gst_rate": gst_pct,
                "total_valuation": valuation,
                "stock_status": status,
                "supplier_name": p.primary_supplier.vendor_name if p.primary_supplier else "Unassigned",
            }
        )

        p_bucket = pivot[(p.category, p.sub_category)]
        p_bucket["skus"] += 1
        p_bucket["units"] += closing
        p_bucket["valuation"] += valuation

    pivot_rows = [
        {
            "category": cat,
            "sub_category": sub,
            "sku_count": vals["skus"],
            "total_units": vals["units"],
            "total_valuation": round(vals["valuation"], 2),
        }
        for (cat, sub), vals in sorted(pivot.items())
    ]

    return {
        "meta": {
            "company_name": company_name,
            "gstin": gstin,
            "currency_code": currency_code,
            "currency_symbol": currency_sym,
            "warehouse_filter": warehouse or "All Warehouses",
            "category_filter": category or "All Categories",
            "item_type_filter": item_type or "All Item Types",
            "date_range": f"{since.strftime('%Y-%m-%d')} to {now.strftime('%Y-%m-%d')} ({days}D)",
            "generated_by": f"{actor.full_name} ({actor.role.value})" if actor else "System",
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        },
        "summary": {
            "total_skus": len(records),
            "total_units": sum(r["closing_stock"] for r in records),
            "total_valuation": round(sum(r["total_valuation"] for r in records), 2),
            "low_stock_count": sum(1 for r in records if r["stock_status"] == "Low Stock"),
            "out_of_stock_count": sum(1 for r in records if r["stock_status"] == "Out of Stock"),
        },
        "records": records,
        "pivot": pivot_rows,
    }


def generate_styled_excel_workbook(dataset: dict[str, Any]) -> bytes:
    """Build a 3-tab styled .xlsx workbook (Executive Summary, Master Records, Category & Type Pivot)."""
    wb = Workbook()
    meta = dataset["meta"]
    records = dataset["records"]
    pivot_rows = dataset["pivot"]
    cur_sym = meta["currency_symbol"]
    cur_fmt = f'"{cur_sym}"#,##0.00'

    header_fill = PatternFill("solid", fgColor="0F172A")
    subhdr_fill = PatternFill("solid", fgColor="EEF2FF")
    red_fill = PatternFill("solid", fgColor="FEE2E2")
    amber_fill = PatternFill("solid", fgColor="FEF3C7")
    green_fill = PatternFill("solid", fgColor="DCFCE7")
    bold_white = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    bold_dark = Font(name="Calibri", size=11, bold=True, color="0F172A")
    title_font = Font(name="Calibri", size=15, bold=True, color="0F172A")
    thin_border = Border(
        left=Side(style="thin", color="E2E8F0"),
        right=Side(style="thin", color="E2E8F0"),
        top=Side(style="thin", color="E2E8F0"),
        bottom=Side(style="thin", color="E2E8F0"),
    )

    # --- TAB 2 FIRST (Master Inventory Records) so SUMIFS references are clean ---
    ws_exec = wb.active
    ws_exec.title = "Executive Summary"
    ws_master = wb.create_sheet("Master Inventory Records")
    ws_pivot = wb.create_sheet("Category & Type Pivot")

    # Header Block on Master Inventory Records
    ws_master["A1"] = f"{meta['company_name']} — Master Inventory Records"
    ws_master["A1"].font = title_font
    ws_master["A2"] = f"GSTIN: {meta['gstin']} | Warehouse: {meta['warehouse_filter']} | Period: {meta['date_range']}"
    ws_master["A3"] = f"Generated By: {meta['generated_by']} | Timestamp: {meta['generated_at']}"

    master_headers = [
        "SKU Code",
        "Item Name",
        "Primary Category",
        "Sub-Category / Type",
        "HSN/SAC Code",
        "Batch / Serial No.",
        "Warehouse & Rack Bin",
        "Opening Stock",
        "Inward (+)",
        "Outward (-)",
        "Closing Stock",
        f"Unit Cost ({cur_sym})",
        "GST %",
        f"Total Valuation ({cur_sym})",
        "Stock Status",
    ]
    start_row = 5
    for col_idx, heading in enumerate(master_headers, start=1):
        cell = ws_master.cell(row=start_row, column=col_idx, value=heading)
        cell.fill = header_fill
        cell.font = bold_white
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = thin_border

    for r_offset, rec in enumerate(records, start=1):
        row_num = start_row + r_offset
        vals = [
            rec["sku"],
            rec["name"],
            rec["category"],
            rec["sub_category"],
            rec["hsn_code"],
            rec["batch_number"],
            rec["warehouse_bin"],
            rec["opening_stock"],
            rec["inward"],
            rec["outward"],
            rec["closing_stock"],
            rec["unit_cost"],
            rec["gst_rate"] / 100.0,
            rec["total_valuation"],
            rec["stock_status"],
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws_master.cell(row=row_num, column=col_idx, value=val)
            c.border = thin_border
            if col_idx in (12, 14):
                c.number_format = cur_fmt
            elif col_idx == 13:
                c.number_format = "0.0%"
            elif col_idx in (8, 9, 10, 11):
                c.number_format = "#,##0"
                c.alignment = Alignment(horizontal="right")

        status_cell = ws_master.cell(row=row_num, column=15)
        if rec["stock_status"] == "Out of Stock":
            for col_idx in range(1, 16):
                ws_master.cell(row=row_num, column=col_idx).fill = red_fill
        elif rec["stock_status"] == "Low Stock":
            for col_idx in range(1, 16):
                ws_master.cell(row=row_num, column=col_idx).fill = amber_fill
        else:
            status_cell.fill = green_fill

    last_master_row = start_row + max(1, len(records))
    ws_master.freeze_panes = f"A{start_row + 1}"
    ws_master.auto_filter.ref = f"A{start_row}:O{last_master_row}"

    col_widths = [16, 32, 18, 18, 14, 18, 18, 14, 12, 12, 14, 16, 10, 18, 15]
    for idx, width in enumerate(col_widths, start=1):
        ws_master.column_dimensions[get_column_letter(idx)].width = width

    # --- TAB 1: Executive Summary (KPIs + SUMIFS + Bar Chart) ---
    ws_exec["A1"] = f"{meta['company_name']} — Inventory Valuation & Audit Summary"
    ws_exec["A1"].font = title_font
    ws_exec["A2"] = f"GSTIN: {meta['gstin']} | Warehouse: {meta['warehouse_filter']} | Range: {meta['date_range']}"
    ws_exec["A3"] = f"Generated By: {meta['generated_by']} | {meta['generated_at']}"

    kpi_rows = [
        ("Total Active SKUs", dataset["summary"]["total_skus"], "#,##0"),
        ("Total Closing Units", dataset["summary"]["total_units"], "#,##0"),
        (f"Total Inventory Valuation ({cur_sym})", dataset["summary"]["total_valuation"], cur_fmt),
        ("Low Stock SKUs", dataset["summary"]["low_stock_count"], "#,##0"),
        ("Out of Stock SKUs", dataset["summary"]["out_of_stock_count"], "#,##0"),
    ]
    ws_exec["A5"] = "Executive KPI Metric"
    ws_exec["B5"] = "Value"
    for c in (ws_exec["A5"], ws_exec["B5"]):
        c.fill = header_fill
        c.font = bold_white
    for idx, (label, val, num_fmt) in enumerate(kpi_rows, start=6):
        c1 = ws_exec.cell(row=idx, column=1, value=label)
        c2 = ws_exec.cell(row=idx, column=2, value=val)
        c1.font = bold_dark
        c2.number_format = num_fmt
        c1.border = thin_border
        c2.border = thin_border

    categories = sorted({r["category"] for r in records})
    cat_hdr_row = 12
    for col_idx, h in enumerate(["Category", "Closing Units (SUMIFS)", f"Stock Valuation ({cur_sym})"], start=1):
        c = ws_exec.cell(row=cat_hdr_row, column=col_idx, value=h)
        c.fill = header_fill
        c.font = bold_white
        c.border = thin_border

    data_start = start_row + 1
    data_end = start_row + len(records)
    for idx, cat in enumerate(categories, start=cat_hdr_row + 1):
        c_name = ws_exec.cell(row=idx, column=1, value=cat)
        if records:
            c_units = ws_exec.cell(
                row=idx,
                column=2,
                value=f"=SUMIFS('Master Inventory Records'!K{data_start}:K{data_end},'Master Inventory Records'!C{data_start}:C{data_end},A{idx})",
            )
            c_val = ws_exec.cell(
                row=idx,
                column=3,
                value=f"=SUMIFS('Master Inventory Records'!N{data_start}:N{data_end},'Master Inventory Records'!C{data_start}:C{data_end},A{idx})",
            )
        else:
            c_units = ws_exec.cell(row=idx, column=2, value=0)
            c_val = ws_exec.cell(row=idx, column=3, value=0)

        c_units.number_format = "#,##0"
        c_val.number_format = cur_fmt
        for c in (c_name, c_units, c_val):
            c.border = thin_border

    if categories:
        chart = BarChart()
        chart.title = f"Stock Valuation by Category ({cur_sym})"
        chart.y_axis.title = f"Valuation ({cur_sym})"
        chart.x_axis.title = "Category"
        data_ref = Reference(ws_exec, min_col=3, min_row=cat_hdr_row, max_row=cat_hdr_row + len(categories))
        cats_ref = Reference(ws_exec, min_col=1, min_row=cat_hdr_row + 1, max_row=cat_hdr_row + len(categories))
        chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats_ref)
        chart.legend = None
        chart.width = 16
        chart.height = 9
        ws_exec.add_chart(chart, "E5")

    ws_exec.column_dimensions["A"].width = 34
    ws_exec.column_dimensions["B"].width = 24
    ws_exec.column_dimensions["C"].width = 26

    # --- TAB 3: Category & Type Pivot ---
    ws_pivot["A1"] = f"{meta['company_name']} — Category & Item Type Breakdown"
    ws_pivot["A1"].font = title_font
    pivot_headers = ["Primary Category", "Sub-Category / Item Type", "SKU Count", "Total Units", f"Capital Locked ({cur_sym})"]
    for col_idx, h in enumerate(pivot_headers, start=1):
        c = ws_pivot.cell(row=3, column=col_idx, value=h)
        c.fill = header_fill
        c.font = bold_white
        c.border = thin_border

    for idx, prow in enumerate(pivot_rows, start=4):
        vals = [prow["category"], prow["sub_category"], prow["sku_count"], prow["total_units"], prow["total_valuation"]]
        for col_idx, val in enumerate(vals, start=1):
            c = ws_pivot.cell(row=idx, column=col_idx, value=val)
            c.border = thin_border
            if col_idx == 5:
                c.number_format = cur_fmt
            elif col_idx in (3, 4):
                c.number_format = "#,##0"

    total_row = 4 + len(pivot_rows)
    ws_pivot.cell(row=total_row, column=1, value="GRAND TOTAL").font = bold_dark
    ws_pivot.cell(row=total_row, column=1).fill = subhdr_fill
    ws_pivot.cell(row=total_row, column=2, value="").fill = subhdr_fill
    c_sku_sum = ws_pivot.cell(row=total_row, column=3, value=f"=SUM(C4:C{max(4, total_row - 1)})" if pivot_rows else 0)
    c_unit_sum = ws_pivot.cell(row=total_row, column=4, value=f"=SUM(D4:D{max(4, total_row - 1)})" if pivot_rows else 0)
    c_val_sum = ws_pivot.cell(row=total_row, column=5, value=f"=SUM(E4:E{max(4, total_row - 1)})" if pivot_rows else 0)
    c_val_sum.number_format = cur_fmt
    for c in (c_sku_sum, c_unit_sum, c_val_sum):
        c.font = bold_dark
        c.fill = subhdr_fill
        c.border = thin_border

    for idx, w in enumerate([24, 26, 14, 16, 22], start=1):
        ws_pivot.column_dimensions[get_column_letter(idx)].width = w

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def build_enterprise_analytics_suite(
    db: Session,
    *,
    organization_id: int | None = None,
    days: int = 30,
    employee_id: int | None = None,
    product_id: int | None = None,
) -> dict[str, Any]:
    """Compute real database-backed enterprise analytics: damage loss, supplier SLA, staff activity, turnover & predictions."""
    since = datetime.now(timezone.utc) - timedelta(days=days)

    prod_stmt = select(Product).where(Product.is_active.is_(True))
    if organization_id is not None:
        prod_stmt = prod_stmt.where(Product.organization_id == organization_id)
    if product_id is not None:
        prod_stmt = prod_stmt.where(Product.id == product_id)
    products = list(db.scalars(prod_stmt).all())

    mov_stmt = (
        select(StockMovement)
        .join(Product, StockMovement.product_id == Product.id)
        .options(joinedload(StockMovement.product), joinedload(StockMovement.user))
    )
    if organization_id is not None:
        mov_stmt = mov_stmt.where(Product.organization_id == organization_id)
    if employee_id is not None:
        mov_stmt = mov_stmt.where(StockMovement.user_id == employee_id)
    if product_id is not None:
        mov_stmt = mov_stmt.where(StockMovement.product_id == product_id)
    movements = [m for m in db.scalars(mov_stmt).all() if _ensure_aware(m.created_at) >= since]

    # 1. Damaged & Lost Stock Report
    damage_by_sku: dict[str, dict[str, Any]] = {}
    total_damaged_units = 0
    total_damage_cost = Decimal("0.00")
    for m in movements:
        if m.movement_type == MovementType.DAMAGE and m.product:
            units = abs(m.quantity_delta)
            loss = Decimal(units) * m.product.cost_price
            total_damaged_units += units
            total_damage_cost += loss
            bucket = damage_by_sku.setdefault(
                m.product.sku,
                {"sku": m.product.sku, "name": m.product.name, "units": 0, "cost_loss": Decimal("0.00")},
            )
            bucket["units"] += units
            bucket["cost_loss"] += loss

    damage_report = [
        {"sku": v["sku"], "name": v["name"], "units": v["units"], "cost_loss": float(v["cost_loss"])}
        for v in sorted(damage_by_sku.values(), key=lambda x: x["cost_loss"], reverse=True)
    ]

    # 2. Employee Activity Report (issues, returns, inbound)
    staff_map: dict[str, dict[str, Any]] = {}
    for m in movements:
        uname = m.user.username if m.user else "system"
        fname = m.user.full_name if m.user else "System Automation"
        row = staff_map.setdefault(
            uname,
            {"username": uname, "full_name": fname, "moves": 0, "issued": 0, "returned": 0, "inbound": 0},
        )
        row["moves"] += 1
        if m.movement_type == MovementType.OUTBOUND:
            row["issued"] += abs(m.quantity_delta)
        elif m.movement_type == MovementType.RETURN:
            row["returned"] += abs(m.quantity_delta)
        elif m.movement_type == MovementType.INBOUND:
            row["inbound"] += abs(m.quantity_delta)

    employee_activity = sorted(staff_map.values(), key=lambda x: x["moves"], reverse=True)

    # 3. Supplier Performance Report
    pos = list(
        db.scalars(
            select(PurchaseOrder).options(joinedload(PurchaseOrder.supplier))
        ).all()
    )
    sup_perf: dict[str, dict[str, Any]] = {}
    for po in pos:
        if organization_id is not None and po.supplier and po.supplier.organization_id not in (None, organization_id):
            continue
        vname = po.supplier.vendor_name if po.supplier else f"Supplier #{po.supplier_id}"
        entry = sup_perf.setdefault(
            vname,
            {"vendor_name": vname, "total_pos": 0, "received_pos": 0, "total_spend": Decimal("0.00")},
        )
        entry["total_pos"] += 1
        if po.status == PurchaseOrderStatus.RECEIVED:
            entry["received_pos"] += 1
        entry["total_spend"] += po.total_amount

    supplier_performance = [
        {
            "vendor_name": v["vendor_name"],
            "total_pos": v["total_pos"],
            "received_pos": v["received_pos"],
            "completion_rate": round((v["received_pos"] / v["total_pos"]) * 100, 1) if v["total_pos"] else 0.0,
            "total_spend": float(v["total_spend"]),
        }
        for v in sorted(sup_perf.values(), key=lambda x: x["total_spend"], reverse=True)
    ]

    # 4. Inventory Turnover & Low-Stock Predictions
    outbound_by_pid: dict[int, int] = defaultdict(int)
    for m in movements:
        if m.movement_type == MovementType.OUTBOUND:
            outbound_by_pid[m.product_id] += abs(m.quantity_delta)

    turnover_predictions: list[dict[str, Any]] = []
    for p in products:
        out_qty = outbound_by_pid.get(p.id, 0)
        daily_rate = out_qty / max(1, days)
        days_of_cover = round(p.current_stock / daily_rate, 1) if daily_rate > 0 else None
        annual_turnover = round((daily_rate * 365) / max(1, p.current_stock), 2) if p.current_stock > 0 else 0.0
        turnover_predictions.append(
            {
                "sku": p.sku,
                "name": p.name,
                "current_stock": p.current_stock,
                "reorder_point": p.reorder_point,
                "outbound_in_window": out_qty,
                "daily_burn": round(daily_rate, 2),
                "days_of_cover": days_of_cover,
                "annual_turnover": annual_turnover,
            }
        )
    turnover_predictions.sort(key=lambda x: (x["days_of_cover"] if x["days_of_cover"] is not None else 99999))

    current_inventory_cost = sum((p.cost_price * p.current_stock for p in products), Decimal("0.00"))
    return {
        "window_days": days,
        "current_inventory_cost": float(current_inventory_cost),
        "total_damaged_units": total_damaged_units,
        "total_damage_cost": float(total_damage_cost),
        "damage_report": damage_report,
        "employee_activity": employee_activity,
        "supplier_performance": supplier_performance,
        "turnover_predictions": turnover_predictions,
    }
