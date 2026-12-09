"""Dashboard KPI, analytics, and multi-format report export endpoints."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_tenant_org_id, require_permission, require_roles
from app.db.session import get_db
from app.models.user import INTERNAL_READ_ROLES, User
from app.schemas.dashboard import DashboardAnalyticsOut
from app.services.reporting_service import (
    build_enterprise_analytics_suite,
    build_inventory_report_dataset,
    generate_styled_excel_workbook,
    get_dashboard_analytics,
)

router = APIRouter(tags=["Dashboard & Reports"])


@router.get("/dashboard/analytics", response_model=DashboardAnalyticsOut)
def dashboard_analytics(
    timeframe: Literal["30D", "6M", "1Y"] = Query(default="6M"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles(*INTERNAL_READ_ROLES, check_csrf=False)),
) -> DashboardAnalyticsOut:
    return get_dashboard_analytics(db, timeframe=timeframe)


@router.get("/reports/export-data")
def reports_export_data(
    category: str | None = Query(default=None),
    item_type: str | None = Query(default=None),
    warehouse: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("export_data", check_csrf=False)),
) -> dict:
    """Return structured granular inventory & category/type breakdown data for PDF/client reporting."""
    return build_inventory_report_dataset(
        db,
        category=category or None,
        item_type=item_type or None,
        warehouse=warehouse or None,
        days=days,
        actor=actor,
    )


@router.get("/reports/export/excel")
def export_excel_report(
    category: str | None = Query(default=None),
    item_type: str | None = Query(default=None),
    warehouse: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("export_data", check_csrf=False)),
) -> Response:
    """Download a multi-tab styled .xlsx workbook with SUMIFS, bar chart, frozen headers, and color status fills."""
    dataset = build_inventory_report_dataset(
        db,
        category=category or None,
        item_type=item_type or None,
        warehouse=warehouse or None,
        days=days,
        actor=actor,
    )
    xlsx_bytes = generate_styled_excel_workbook(dataset)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="zenostock-inventory-report-{stamp}.xlsx"'},
    )


@router.get("/reports/enterprise")
def enterprise_reports(
    days: int = Query(default=30, ge=1, le=365),
    employee_id: int | None = Query(default=None, gt=0),
    product_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("export_data", check_csrf=False)),
) -> dict:
    """Return real database-backed damage loss, supplier SLA, employee activity, and turnover predictions."""
    return build_enterprise_analytics_suite(
        db,
        organization_id=get_tenant_org_id(actor),
        days=days,
        employee_id=employee_id,
        product_id=product_id,
    )
