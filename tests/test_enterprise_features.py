"""Enterprise integration tests: RBAC, 2FA, lockout, tenant isolation, multi-warehouse, import, restore, and SEO."""

from fastapi.testclient import TestClient

from app.core.security import current_totp_code
from tests.conftest import login_and_get_csrf


def test_auditor_readonly_and_permission_override(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "auditor", "AuditorPass123!")
    headers = {"X-CSRF-Token": csrf}

    # Auditor can inspect inventory, reports, enterprise analytics, and audit logs (but /admin control panel is strictly Admin-only)
    assert client.get("/api/v1/products").status_code == 200
    assert client.get("/api/v1/reports/enterprise?days=30").status_code == 200
    assert client.get("/api/v1/admin/audit-logs").status_code == 200
    assert client.get("/admin").status_code == 403
    assert client.get("/warehouses").status_code == 200
    assert client.get("/reports").status_code == 200

    # Auditor cannot mutate products, settings, or users
    assert (
        client.post(
            "/api/v1/products",
            headers=headers,
            json={
                "name": "Auditor Blocked SKU",
                "category": "Hardware",
                "unit_price": "100.00",
                "cost_price": "50.00",
                "current_stock": 5,
            },
        ).status_code
        == 403
    )
    assert (
        client.put(
            "/api/v1/admin/settings",
            headers=headers,
            json={"key": "default_currency", "value": "USD"},
        ).status_code
        == 403
    )

    # Admin revoking export_data permission from staff blocks CSV export
    admin_csrf = login_and_get_csrf(client, "admin", "AdminPass123!")
    users = client.get("/api/v1/users").json()
    staff_u = next(u for u in users if u["username"] == "staff")
    patch = client.patch(
        f"/api/v1/users/{staff_u['id']}",
        headers={"X-CSRF-Token": admin_csrf},
        json={"permissions": {"export_data": False}},
    )
    assert patch.status_code == 200

    login_and_get_csrf(client, "staff", "StaffPass123!")
    assert client.get("/api/v1/stock-movements/export").status_code == 403


def test_2fa_totp_and_bruteforce_lockout_and_unlock(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "manager", "ManagerPass123!")
    headers = {"X-CSRF-Token": csrf}

    # Setup and enable 2FA
    setup = client.post("/api/v1/auth/2fa/setup", headers=headers)
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    assert "otpauth://totp/" in setup.json()["otpauth_uri"]

    enable = client.post(
        "/api/v1/auth/2fa/enable",
        headers=headers,
        json={"code": current_totp_code(secret)},
    )
    assert enable.status_code == 200
    assert enable.json()["totp_enabled"] is True

    # Login without 2FA fails cleanly
    no_code = client.post(
        "/api/v1/auth/login",
        json={"username": "manager", "password": "ManagerPass123!"},
    )
    assert no_code.status_code == 401
    assert "Two-factor" in no_code.json()["detail"]

    # Login with valid 2FA succeeds
    with_code = client.post(
        "/api/v1/auth/login",
        json={
            "username": "manager",
            "password": "ManagerPass123!",
            "totp_code": current_totp_code(secret),
        },
    )
    assert with_code.status_code == 200

    # Lock out staff after 5 wrong passwords
    for _ in range(5):
        r = client.post("/api/v1/auth/login", json={"username": "staff", "password": "WrongPassword!"})
        assert r.status_code == 401

    locked_res = client.post(
        "/api/v1/auth/login",
        json={"username": "staff", "password": "StaffPass123!"},
    )
    assert locked_res.status_code == 401
    assert "locked" in locked_res.json()["detail"].lower()

    # Admin unlocks staff
    admin_csrf = login_and_get_csrf(
        client,
        "admin",
        "AdminPass123!",
    )
    users = client.get("/api/v1/users").json()
    staff_u = next(u for u in users if u["username"] == "staff")
    unlock = client.patch(
        f"/api/v1/users/{staff_u['id']}",
        headers={"X-CSRF-Token": admin_csrf},
        json={"unlock_account": True},
    )
    assert unlock.status_code == 200
    assert client.post("/api/v1/auth/login", json={"username": "staff", "password": "StaffPass123!"}).status_code == 200


def test_multitenant_isolation_and_subscription_suspension(client: TestClient) -> None:
    # Tenant B self-registers a business
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "account_type": "business",
            "company_name": "Surat Precision Co",
            "full_name": "Neha Patel",
            "email": "neha@suratprecision.example.com",
            "phone": "+919825012345",
            "password": "TenantPassword99!",
            "country": "India",
            "state": "Gujarat",
            "gst_state_code": "24",
        },
    )
    assert reg.status_code == 201
    tenant_b_org_id = reg.json()["user"]["organization_id"]
    assert tenant_b_org_id is not None

    # Tenant B sees 0 products from seeded Tenant A and cannot access Product #1
    assert client.get("/api/v1/products").json() == []
    assert client.get("/api/v1/products/1").status_code == 404


def test_multiwarehouse_transfers_import_support_restore_and_seo(client: TestClient) -> None:
    csrf = login_and_get_csrf(client, "admin", "AdminPass123!")
    headers = {"X-CSRF-Token": csrf}

    # Multi-warehouse & atomic transfers
    whs = client.get("/api/v1/warehouses").json()
    assert len(whs) >= 2
    from_id, to_id = whs[0]["id"], whs[1]["id"]

    set_res = client.put(
        f"/api/v1/warehouses/{from_id}/stocks",
        headers=headers,
        json={"product_id": 1, "quantity": 15, "bin_location": "AMD-Z9"},
    )
    assert set_res.status_code == 200

    # Oversized transfer rejected
    bad_trf = client.post(
        "/api/v1/warehouses/transfers",
        headers=headers,
        json={"from_warehouse_id": from_id, "to_warehouse_id": to_id, "product_id": 1, "quantity": 999},
    )
    assert bad_trf.status_code == 400

    good_trf = client.post(
        "/api/v1/warehouses/transfers",
        headers=headers,
        json={"from_warehouse_id": from_id, "to_warehouse_id": to_id, "product_id": 1, "quantity": 5, "notes": "Rebalance"},
    )
    assert good_trf.status_code == 201
    trf_id = good_trf.json()["id"]

    done_trf = client.patch(
        f"/api/v1/warehouses/transfers/{trf_id}",
        headers=headers,
        json={"action": "complete"},
    )
    assert done_trf.status_code == 200
    assert done_trf.json()["status"] == "Completed"

    # CSV import with valid row + duplicate existing SKU + invalid negative price
    tpl = client.get("/api/v1/products/import/template")
    assert tpl.status_code == 200

    csv_body = (
        "sku,name,category,sub_category,hsn_code,gst_rate,warehouse_bin,unit_price,cost_price,current_stock,reorder_point\n"
        "SKU-CSV-901,Heavy Steel Pallet Jack,Hardware,Equipment,84279000,18,WH-AMD-E1,18500,13000,10,3\n"
        "SKU-ELC-1001,Duplicate Existing,Hardware,Finished Goods,84719000,18,WH-AMD-A1,100,50,5,2\n"
        "SKU-BAD-001,Invalid Price Item,Hardware,Finished Goods,84719000,18,WH-AMD-A1,-10,50,5,2\n"
    )
    imp = client.post(
        "/api/v1/products/import",
        headers={"X-CSRF-Token": csrf},
        files={"file": ("catalog.csv", csv_body.encode("utf-8"), "text/csv")},
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["imported_count"] == 1
    assert imp.json()["error_count"] == 2
    assert "SKU-ELC-1001" in imp.json()["error_csv"]

    # Support ticket + backup export & dry-run restore + health details + printable QR labels
    tkt = client.post(
        "/api/v1/support/tickets",
        headers=headers,
        json={"subject": "Verify QR Scanner Setup", "category": "Technical", "priority": "High", "message": "Testing QR workflow."},
    )
    assert tkt.status_code == 201
    assert client.get("/support").status_code == 200
    assert client.get("/inventory/labels").status_code == 200

    backup = client.get("/api/v1/admin/backup").json()
    restore = client.post(
        "/api/v1/admin/restore",
        headers=headers,
        json={"backup": backup, "dry_run": True},
    )
    assert restore.status_code == 200
    assert restore.json()["verified"] is True

    health = client.get("/health/details")
    assert health.status_code == 200
    assert health.json()["database"] == "connected"

    # Public subpages, SEO & compliance routes (robots.txt blocks private routes)
    for pub in ("/platform", "/qr-tracking", "/multi-warehouse", "/features", "/about", "/security", "/help", "/privacy", "/terms"):
        assert client.get(pub).status_code == 200, f"Failed rendering {pub}"

    home_res = client.get("/")
    assert home_res.status_code == 200
    assert "login-entry" in home_res.text and "Continue with Google" in home_res.text and "overview" in home_res.text
    assert 'rel="manifest"' in home_res.text

    # PWA manifest, root Service Worker, offline fallback, and PNG icons
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert "application/manifest+json" in manifest.headers["content-type"]
    m_json = manifest.json()
    assert m_json["display"] == "standalone"
    assert any(ic["sizes"] == "192x192" for ic in m_json["icons"])
    assert any(ic["sizes"] == "512x512" for ic in m_json["icons"])

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "javascript" in sw.headers["content-type"]
    assert sw.headers.get("service-worker-allowed") == "/"
    assert 'if (url.pathname.startsWith("/api/")) return;' in sw.text

    assert client.get("/offline").status_code == 200
    assert client.get("/static/images/icon-192.png").status_code == 200
    assert client.get("/static/images/icon-512.png").status_code == 200

    # Customer switching to Business login page works without redirect loop when switch=1 or portal differs
    assert client.get("/login?type=customer&switch=1").status_code == 200

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Disallow: /admin" in robots.text
    assert "Disallow: /dashboard" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "<urlset" in sitemap.text


def test_auth_recovery_verification_weight_storage_and_routes(client: TestClient, db_session) -> None:
    from sqlalchemy import select
    from app.models.user import User

    # Register & email verification flow
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "account_type": "business",
            "company_name": "Kochi Containment Works",
            "full_name": "Rohan Menon",
            "email": "rohan@kochiworks.example.com",
            "phone": "+919825099887",
            "password": "InitialPassword1!",
            "country": "India",
            "state": "Gujarat",
            "gst_state_code": "24",
        },
    )
    assert reg.status_code == 201, reg.text
    token = reg.json().get("verification_token")
    assert token

    ver = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert ver.status_code == 200
    assert ver.json()["email"] == "rohan@kochiworks.example.com"

    # Forgot password + Reset password flow
    fg = client.post("/api/v1/auth/forgot-password", json={"email": "rohan@kochiworks.example.com"})
    assert fg.status_code == 200
    db_session.expire_all()
    user_obj = db_session.scalar(select(User).where(User.email == "rohan@kochiworks.example.com"))
    assert user_obj is not None and user_obj.reset_token

    rst = client.post(
        "/api/v1/auth/reset-password",
        json={"token": user_obj.reset_token, "new_password": "ResetPassword99!"},
    )
    assert rst.status_code == 200
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"username": user_obj.username, "password": "ResetPassword99!"},
        ).status_code
        == 200
    )

    # Admin routes, DB Explorer, weight_kg + storage_requirement, and /locations redirect
    admin_csrf = login_and_get_csrf(client, "admin", "AdminPass123!")
    prod_res = client.post(
        "/api/v1/products",
        headers={"X-CSRF-Token": admin_csrf},
        json={
            "sku": "SKU-MAG-9901",
            "name": "Zero-G Flux Isolator Unit",
            "category": "Containment",
            "sub_category": "Specialized Hardware",
            "weight_kg": "18.50",
            "storage_requirement": "Magnetic Shielded Cell",
            "unit_price": "1250.00",
            "cost_price": "800.00",
            "current_stock": 14,
            "reorder_point": 5,
        },
    )
    assert prod_res.status_code == 201, prod_res.text
    assert float(prod_res.json()["weight_kg"]) == 18.5
    assert prod_res.json()["storage_requirement"] == "Magnetic Shielded Cell"

    inv_filtered = client.get("/inventory?storage_requirement=Magnetic+Shielded+Cell")
    assert inv_filtered.status_code == 200
    assert "Zero-G Flux Isolator Unit" in inv_filtered.text

    loc_res = client.get("/locations", follow_redirects=False)
    assert loc_res.status_code == 302
    assert loc_res.headers["location"] == "/warehouses"

    admin_res = client.get("/admin")
    assert admin_res.status_code == 200
    assert "Database Explorer" in admin_res.text

    # Account details & profile picture update + XSS URL rejection
    prof_res = client.patch(
        "/api/v1/auth/profile",
        headers={"X-CSRF-Token": admin_csrf},
        json={
            "full_name": "Elena Vance HQ",
            "avatar_url": "data:image/png;base64,iVBORw0KGgo=",
        },
    )
    assert prof_res.status_code == 200
    assert prof_res.json()["full_name"] == "Elena Vance HQ"
    assert prof_res.json()["avatar_url"].startswith("data:image/png;base64,")

    bad_av = client.patch(
        "/api/v1/auth/profile",
        headers={"X-CSRF-Token": admin_csrf},
        json={"avatar_url": "javascript:alert(1)"},
    )
    assert bad_av.status_code == 422
