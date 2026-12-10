"""Dashboard analytics, timeframe switching, SSR HTML rendering, and Admin tests."""

from fastapi.testclient import TestClient

from tests.conftest import login_and_get_csrf


def test_dashboard_analytics_timeframes_and_ssr_pages(client: TestClient) -> None:
    login_and_get_csrf(client, "admin", "AdminPass123!")

    res_6m = client.get("/api/v1/dashboard/analytics")
    assert res_6m.status_code == 200
    data = res_6m.json()
    assert data["total_active_skus"] == 12
    assert data["low_stock_count"] >= 2
    assert float(data["total_cost_value"]) > 0
    assert float(data["total_retail_value"]) > float(data["total_cost_value"])
    assert len(data["monthly_sales_vs_expenditure"]) == 6
    assert len(data["stock_by_category"]) >= 4

    res_30d = client.get("/api/v1/dashboard/analytics?timeframe=30D")
    assert res_30d.status_code == 200
    assert len(res_30d.json()["monthly_sales_vs_expenditure"]) == 5

    res_1y = client.get("/api/v1/dashboard/analytics?timeframe=1Y")
    assert res_1y.status_code == 200
    assert len(res_1y.json()["monthly_sales_vs_expenditure"]) == 12

    for path in ("/", "/dashboard", "/inventory", "/movements", "/suppliers", "/orders", "/reports", "/brochure", "/admin"):
        page = client.get(path)
        assert page.status_code == 200, f"Failed rendering {path}"

    # Bills render cleanly for seeded SO & PO
    assert client.get("/orders/sales/1/bill").status_code == 200
    assert client.get("/orders/purchase/1/bill").status_code == 200


def test_reports_export_data_and_styled_excel_workbook(client: TestClient) -> None:
    import io
    from openpyxl import load_workbook

    login_and_get_csrf(client, "manager", "ManagerPass123!")

    data_res = client.get("/api/v1/reports/export-data")
    assert data_res.status_code == 200
    payload = data_res.json()
    assert payload["summary"]["total_skus"] == 12
    assert len(payload["pivot"]) >= 4

    xl_res = client.get("/api/v1/reports/export/excel")
    assert xl_res.status_code == 200
    assert "spreadsheetml" in xl_res.headers["content-type"]

    wb = load_workbook(io.BytesIO(xl_res.content))
    assert wb.sheetnames == ["Executive Summary", "Master Inventory Records", "Category & Type Pivot"]
    assert wb["Master Inventory Records"].max_row == 17  # header at row 5 + 12 seeded SKUs


def test_admin_settings_currency_rendering_audit_logs_and_backup(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "admin", "AdminPass123!")
    headers = {"X-CSRF-Token": csrf}

    # Switch currency to INR and verify ₹ appears on SSR dashboard
    set_cur = client.put(
        "/api/v1/admin/settings",
        headers=headers,
        json={"key": "default_currency", "value": "INR", "description": "Currency"},
    )
    assert set_cur.status_code == 200
    dash_html = client.get("/").text
    assert "₹" in dash_html

    bak_res = client.get("/api/v1/admin/backup")
    assert bak_res.status_code == 200
    assert "application/json" in bak_res.headers["content-type"]
    bak_json = bak_res.json()
    assert bak_json["counts"]["users"] == 4
    assert bak_json["counts"]["suppliers"] >= 2
    assert bak_json["counts"]["products"] >= 5
    for user in bak_json["data"]["users"]:
        assert "password_hash" not in user

    logs = client.get("/api/v1/admin/audit-logs").json()
    actions = {entry["action"] for entry in logs}
    assert "USER_LOGIN" in actions
    assert "SETTING_UPDATED" in actions
    assert "DATABASE_BACKUP_EXPORTED" in actions
