"""Purchase Order (Inbound) and Sales Order (Outbound) lifecycle tests."""

from fastapi.testclient import TestClient

from tests.conftest import login_and_get_csrf


def test_purchase_order_partial_and_full_receipt_increments_stock(client: TestClient) -> None:
    staff_csrf = login_and_get_csrf(client, "staff", "StaffPass123!")
    po_res = client.post(
        "/api/v1/purchase-orders",
        headers={"X-CSRF-Token": staff_csrf},
        json={
            "supplier_id": 1,
            "notes": "Urgent printer restock",
            "items": [{"product_id": 2, "quantity_ordered": 10}],
        },
    )
    assert po_res.status_code == 201, po_res.text
    po_id = po_res.json()["id"]
    assert po_res.json()["status"] == "Draft"

    deny = client.patch(
        f"/api/v1/purchase-orders/{po_id}/status",
        headers={"X-CSRF-Token": staff_csrf},
        json={"status": "Ordered"},
    )
    assert deny.status_code == 403

    mgr_csrf = login_and_get_csrf(client, "manager", "ManagerPass123!")
    mgr_headers = {"X-CSRF-Token": mgr_csrf}

    initial_stock = client.get("/api/v1/products/2").json()["current_stock"]

    ordered = client.patch(
        f"/api/v1/purchase-orders/{po_id}/status",
        headers=mgr_headers,
        json={"status": "Ordered"},
    )
    assert ordered.status_code == 200
    assert ordered.json()["status"] == "Ordered"

    partial = client.patch(
        f"/api/v1/purchase-orders/{po_id}/status",
        headers=mgr_headers,
        json={
            "status": "Partially Received",
            "received_items": [{"product_id": 2, "quantity_received_now": 4}],
        },
    )
    assert partial.status_code == 200
    assert partial.json()["status"] == "Partially Received"
    assert client.get("/api/v1/products/2").json()["current_stock"] == initial_stock + 4

    received = client.patch(
        f"/api/v1/purchase-orders/{po_id}/status",
        headers=mgr_headers,
        json={"status": "Received"},
    )
    assert received.status_code == 200
    assert received.json()["status"] == "Received"
    assert client.get("/api/v1/products/2").json()["current_stock"] == initial_stock + 10

    invalid = client.patch(
        f"/api/v1/purchase-orders/{po_id}/status",
        headers=mgr_headers,
        json={"status": "Cancelled"},
    )
    assert invalid.status_code == 400


def test_sales_order_processing_deducts_stock_and_blocks_insufficient(client: TestClient) -> None:
    staff_csrf = login_and_get_csrf(client, "staff", "StaffPass123!")
    bad_so = client.post(
        "/api/v1/sales-orders",
        headers={"X-CSRF-Token": staff_csrf},
        json={
            "customer_name": "Overbuy Corp",
            "items": [{"product_id": 2, "quantity": 50}],
        },
    )
    assert bad_so.status_code == 201
    bad_so_id = bad_so.json()["id"]

    good_so = client.post(
        "/api/v1/sales-orders",
        headers={"X-CSRF-Token": staff_csrf},
        json={
            "customer_name": "Acme Retail",
            "items": [{"product_id": 2, "quantity": 3}],
        },
    )
    assert good_so.status_code == 201
    good_so_id = good_so.json()["id"]

    mgr_csrf = login_and_get_csrf(client, "manager", "ManagerPass123!")
    mgr_headers = {"X-CSRF-Token": mgr_csrf}

    fail_proc = client.patch(
        f"/api/v1/sales-orders/{bad_so_id}/status",
        headers=mgr_headers,
        json={"status": "Processing"},
    )
    assert fail_proc.status_code == 400
    assert fail_proc.json()["error_code"] == "insufficient_stock"
    assert "SKU-ELC-1002" in fail_proc.json()["detail"]

    ok_proc = client.patch(
        f"/api/v1/sales-orders/{good_so_id}/status",
        headers=mgr_headers,
        json={"status": "Processing"},
    )
    assert ok_proc.status_code == 200
    assert ok_proc.json()["status"] == "Processing"
    assert client.get("/api/v1/products/2").json()["current_stock"] == 3

    assert (
        client.patch(
            f"/api/v1/sales-orders/{good_so_id}/status",
            headers=mgr_headers,
            json={"status": "Shipped"},
        ).json()["status"]
        == "Shipped"
    )
    assert (
        client.patch(
            f"/api/v1/sales-orders/{good_so_id}/status",
            headers=mgr_headers,
            json={"status": "Delivered"},
        ).json()["status"]
        == "Delivered"
    )
