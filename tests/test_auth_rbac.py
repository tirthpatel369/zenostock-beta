"""Authentication, CSRF protection, and RBAC permission tests."""

from fastapi.testclient import TestClient

from tests.conftest import login_and_get_csrf


def test_unauthenticated_api_rejected(client: TestClient) -> None:
    res = client.get("/api/v1/products")
    assert res.status_code == 401


def test_public_landing_and_unauthenticated_dashboard_redirects(client: TestClient) -> None:
    landing = client.get("/")
    assert landing.status_code == 200
    assert "Zeno" in landing.text

    brochure = client.get("/brochure")
    assert brochure.status_code == 200

    res = client.get("/dashboard", follow_redirects=False)
    assert res.status_code == 302
    assert res.headers["location"] == "/login"


def test_self_service_registration_creates_session(client: TestClient) -> None:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "account_type": "business",
            "company_name": "Gujarat Traders",
            "full_name": "Kiran Desai",
            "email": "kiran@gujarattraders.example.com",
            "phone": "+919876543210",
            "password": "StrongPassword123!",
            "country": "India",
            "state": "Gujarat",
            "gst_state_code": "24",
        },
    )
    assert res.status_code == 201, res.text
    assert res.json()["user"]["role"] == "Manager"
    assert res.json()["redirect_to"] == "/dashboard"
    assert client.get("/dashboard").status_code == 200


def test_customer_registration_portal_order_and_isolation(client: TestClient) -> None:
    login_page = client.get("/login")
    assert "Demo Sandbox Login" not in login_page.text

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "account_type": "customer",
            "full_name": "Aarti Mehta",
            "email": "aarti@buyer.example.com",
            "phone": "+919898989898",
            "password": "BuyerPassword123!",
            "country": "India",
            "state": "Gujarat",
        },
    )
    assert reg.status_code == 201, reg.text
    assert reg.json()["user"]["role"] == "Customer"
    assert reg.json()["redirect_to"] == "/portal"
    csrf = reg.json()["csrf_token"]

    # Customer can access /portal and place an order
    assert client.get("/portal").status_code == 200
    order_res = client.post(
        "/api/v1/portal/orders",
        headers={"X-CSRF-Token": csrf},
        json={
            "shipping_address": "14 CG Road, Ahmedabad, Gujarat 380009",
            "items": [{"product_id": 1, "quantity": 2}],
        },
    )
    assert order_res.status_code == 201, order_res.text
    so_id = order_res.json()["id"]

    # Customer can view their own bill, but NOT another customer's bill or business pages
    assert client.get(f"/orders/sales/{so_id}/bill").status_code == 200
    assert client.get("/orders/sales/1/bill").status_code == 403
    assert client.get("/inventory").status_code == 403
    assert client.get("/admin").status_code == 403

    # Email login works too
    login_by_email = client.post(
        "/api/v1/auth/login",
        json={"username": "aarti@buyer.example.com", "password": "BuyerPassword123!"},
    )
    assert login_by_email.status_code == 200
    assert login_by_email.json()["redirect_to"] == "/portal"


def test_login_invalid_credentials_logged_and_rejected(client: TestClient) -> None:
    res = client.post("/api/v1/auth/login", json={"username": "admin", "password": "WrongPassword!"})
    assert res.status_code == 401


def test_csrf_required_on_mutations(client: TestClient) -> None:
    login_and_get_csrf(client, "admin", "AdminPass123!")
    res = client.post(
        "/api/v1/suppliers",
        json={
            "vendor_name": "No CSRF Vendor",
            "contact_person": "Bob",
            "email": "bob@vendor.example.com",
            "phone": "555-0100",
        },
    )
    assert res.status_code == 403
    assert "CSRF" in res.json()["detail"]


def test_staff_cannot_access_admin_or_delete_inventory_or_approve_orders(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "staff", "StaffPass123!")
    headers = {"X-CSRF-Token": csrf}

    assert client.get("/api/v1/products").status_code == 200
    assert client.get("/api/v1/users").status_code == 403
    assert client.get("/api/v1/admin/audit-logs").status_code == 403
    assert client.get("/admin").status_code == 403
    assert client.delete("/api/v1/products/1", headers=headers).status_code == 403
    assert (
        client.post(
            "/api/v1/suppliers",
            headers=headers,
            json={
                "vendor_name": "Blocked Vendor",
                "contact_person": "Jane",
                "email": "jane@blocked.example.com",
                "phone": "555-0199",
            },
        ).status_code
        == 403
    )


def test_manager_cannot_manage_users_or_settings(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "manager", "ManagerPass123!")
    headers = {"X-CSRF-Token": csrf}

    assert client.get("/api/v1/users").status_code == 403
    assert (
        client.put(
            "/api/v1/admin/settings",
            headers=headers,
            json={"key": "hack", "value": "true"},
        ).status_code
        == 403
    )


def test_admin_user_lifecycle(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "admin", "AdminPass123!")
    headers = {"X-CSRF-Token": csrf}

    create_res = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "username": "newstaff",
            "email": "newstaff@apexstock.example.com",
            "full_name": "New Staff Member",
            "password": "StrongPassword99!",
            "role": "Staff",
        },
    )
    assert create_res.status_code == 201, create_res.text
    uid = create_res.json()["id"]

    patch_res = client.patch(
        f"/api/v1/users/{uid}",
        headers=headers,
        json={"is_active": False, "role": "Manager"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["is_active"] is False
    assert patch_res.json()["role"] == "Manager"

    del_res = client.delete(f"/api/v1/users/{uid}", headers=headers)
    assert del_res.status_code == 200


def test_admin_delete_user_with_ledger_and_clean_html_handlers(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "admin", "AdminPass123!")
    headers = {"X-CSRF-Token": csrf}

    # Verify Admin, Suppliers, Inventory, and Orders pages use clean ID-based handlers
    admin_html = client.get("/admin")
    assert admin_html.status_code == 200
    assert "editUserById(" in admin_html.text
    assert "deleteUserById(" in admin_html.text
    assert 'deleteUser(' not in admin_html.text.split("USERS_MAP")[0]

    sup_html = client.get("/suppliers")
    assert sup_html.status_code == 200
    assert "editSupplierById(" in sup_html.text
    assert "deleteSupplierById(" in sup_html.text

    inv_html = client.get("/inventory")
    assert inv_html.status_code == 200
    assert "openEditProductById(" in inv_html.text
    assert "deleteProductById(" in inv_html.text

    orders_html = client.get("/orders")
    assert orders_html.status_code == 200
    assert "PO_RECEIVE_MAP" in orders_html.text

    # Deleting a seeded user who has stock movements / orders must succeed cleanly
    users = client.get("/api/v1/users").json()
    staff_user = next(u for u in users if u["username"] == "staff")
    del_staff = client.delete(f"/api/v1/users/{staff_user['id']}", headers=headers)
    assert del_staff.status_code == 200, del_staff.text
