"""Inventory catalog, auto-SKU, low-stock flags, movement ledger, and CSV export tests."""

from fastapi.testclient import TestClient

from tests.conftest import login_and_get_csrf


def test_create_product_auto_sku_and_initial_movement(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "manager", "ManagerPass123!")
    headers = {"X-CSRF-Token": csrf}

    res = client.post(
        "/api/v1/products",
        headers=headers,
        json={
            "name": "USB-C Dock Gen2",
            "description": "Dual 4K dock",
            "category": "Hardware",
            "unit_price": "159.99",
            "cost_price": "92.50",
            "reorder_point": 10,
            "current_stock": 25,
            "primary_supplier_id": 1,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["sku"].startswith("SKU-HAR-")
    assert body["current_stock"] == 25
    assert body["is_low_stock"] is False

    movements = client.get(f"/api/v1/stock-movements?product_id={body['id']}").json()
    assert len(movements) == 1
    assert movements[0]["movement_type"] == "Inbound"
    assert movements[0]["quantity_delta"] == 25


def test_staff_can_log_stock_movements_and_negative_stock_blocked(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "staff", "StaffPass123!")
    headers = {"X-CSRF-Token": csrf}

    adj_add = client.post(
        "/api/v1/products/4/movements",
        headers=headers,
        json={
            "movement_type": "Adjustment",
            "quantity": 6,
            "direction": "add",
            "reason": "Found extra units during bin audit",
        },
    )
    assert adj_add.status_code == 201, adj_add.text
    assert adj_add.json()["stock_before"] == 4
    assert adj_add.json()["stock_after"] == 10

    dmg = client.post(
        "/api/v1/products/4/movements",
        headers=headers,
        json={
            "movement_type": "Damage",
            "quantity": 3,
            "reason": "Water damage in bay B",
        },
    )
    assert dmg.status_code == 201
    assert dmg.json()["stock_after"] == 7

    over_deduct = client.post(
        "/api/v1/products/4/movements",
        headers=headers,
        json={
            "movement_type": "Outbound",
            "quantity": 100,
            "reason": "Erroneous outbound deduction",
        },
    )
    assert over_deduct.status_code == 400
    assert over_deduct.json()["error_code"] == "insufficient_stock"


def test_low_stock_endpoint_and_movements_csv_export(client: TestClient) -> None:
    login_and_get_csrf(client, "staff", "StaffPass123!")
    res = client.get("/api/v1/products/low-stock")
    assert res.status_code == 200
    low_skus = {p["sku"] for p in res.json()}
    assert "SKU-ELC-1002" in low_skus
    assert "SKU-NET-3001" in low_skus

    csv_res = client.get("/api/v1/stock-movements/export")
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "SKU-ELC-1001" in csv_res.text
