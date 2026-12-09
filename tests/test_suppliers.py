"""Supplier CRUD and integrity constraint tests."""

from fastapi.testclient import TestClient

from tests.conftest import login_and_get_csrf


def test_supplier_crud_and_order_protection(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "manager", "ManagerPass123!")
    headers = {"X-CSRF-Token": csrf}

    create_res = client.post(
        "/api/v1/suppliers",
        headers=headers,
        json={
            "vendor_name": "Pacific Tech Distributors",
            "contact_person": "Samira Patel",
            "email": "sales@pacifictech.example.com",
            "phone": "+1-555-0177",
            "address": "100 Harbor Dr, San Diego, CA",
            "payment_terms": "Net 60",
        },
    )
    assert create_res.status_code == 201
    sid = create_res.json()["id"]

    upd = client.patch(
        f"/api/v1/suppliers/{sid}",
        headers=headers,
        json={"payment_terms": "Net 30"},
    )
    assert upd.status_code == 200
    assert upd.json()["payment_terms"] == "Net 30"

    assert client.delete(f"/api/v1/suppliers/{sid}", headers=headers).status_code == 200
    assert client.delete("/api/v1/suppliers/1", headers=headers).status_code == 409
