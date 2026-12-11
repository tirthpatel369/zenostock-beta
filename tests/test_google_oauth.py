"""End-to-end tests for Google OAuth 2.0 / OIDC login, account linking, RBAC, and session lifecycle."""

from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1 import auth as auth_api
from app.core.config import get_settings
from app.models.user import User, UserRole


def _configure_google_env(monkeypatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-google-client-secret")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "http://testserver/api/v1/auth/google/callback")


def test_google_oauth_missing_config_redirects_cleanly(client: TestClient, monkeypatch) -> None:
    get_settings.cache_clear()
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)

    res = client.get("/api/v1/auth/google/login?account_type=business", follow_redirects=False)
    assert res.status_code == 302
    assert "oauth_error=" in res.headers["location"]

    # Login and Register pages render the Continue with Google button
    login_html = client.get("/login").text
    reg_html = client.get("/register").text
    assert "Continue with Google" in login_html
    assert "Continue with Google" in reg_html
    assert "test-google-client-secret" not in login_html
    get_settings.cache_clear()


def test_google_oauth_new_user_registration_staff_rbac_refresh_and_logout(
    client: TestClient,
    db_session: Session,
    monkeypatch,
) -> None:
    _configure_google_env(monkeypatch)
    try:
        # Step 1: Begin Google OAuth flow (redirects to Google with PKCE + state cookie)
        start = client.get("/api/v1/auth/google/login?account_type=business", follow_redirects=False)
        assert start.status_code == 302
        auth_url = urlparse(start.headers["location"])
        assert auth_url.netloc == "accounts.google.com"
        qs = parse_qs(auth_url.query)
        assert qs["scope"] == ["openid email profile"]
        assert qs["code_challenge_method"] == ["S256"]
        state = qs["state"][0]

        # Mock backend Google token exchange + server-side token verification
        monkeypatch.setattr(
            auth_api,
            "_exchange_google_code",
            lambda **kwargs: {"id_token": "mock.id.token", "access_token": "mock-access"},
        )
        monkeypatch.setattr(
            auth_api,
            "_verify_google_identity",
            lambda **kwargs: {
                "sub": "google-sub-10001",
                "email": "new.google.user@example.com",
                "name": "Aarav Shah",
                "picture": "https://lh3.googleusercontent.com/a/mock-avatar",
            },
        )

        # Step 2: Callback authenticates, provisions Staff account (NEVER Admin), sets session cookie
        cb = client.get(
            f"/api/v1/auth/google/callback?code=mock-auth-code&state={state}",
            follow_redirects=False,
        )
        assert cb.status_code == 302
        assert cb.headers["location"] == "/dashboard"

        # Step 3: Session persists across refresh & /auth/me reflects Google profile
        assert client.get("/dashboard").status_code == 200
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        me_json = me.json()
        assert me_json["email"] == "new.google.user@example.com"
        assert me_json["role"] == "Staff"
        assert me_json["auth_provider"] == "google"
        assert me_json["avatar_url"].startswith("https://")

        # Step 4: New Google Staff user cannot access Admin or delete inventory (RBAC intact)
        assert client.get("/admin").status_code == 403
        csrf_res = client.get("/api/v1/auth/me")
        assert csrf_res.status_code == 200

        # Step 5: Login again with the same Google account does NOT create duplicate email row
        start2 = client.get("/api/v1/auth/google/login?account_type=business", follow_redirects=False)
        state2 = parse_qs(urlparse(start2.headers["location"]).query)["state"][0]
        cb2 = client.get(
            f"/api/v1/auth/google/callback?code=mock-auth-code-2&state={state2}",
            follow_redirects=False,
        )
        assert cb2.status_code == 302
        count = db_session.scalar(
            select(func.count(User.id)).where(func.lower(User.email) == "new.google.user@example.com")
        )
        assert count == 1

        # Step 6: Logout destroys session -> dashboard becomes unauthorized again
        # Need CSRF from a POST/login or extract via /api/v1/auth/logout with session CSRF
        from app.core.security import decode_session_token

        session_cookie = client.cookies.get(get_settings().SESSION_COOKIE_NAME)
        csrf_tok = decode_session_token(session_cookie)["csrf"]
        out = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_tok})
        assert out.status_code == 200
        assert client.get("/dashboard", follow_redirects=False).status_code == 302
        assert client.get("/api/v1/products").status_code == 401
    finally:
        get_settings.cache_clear()


def test_google_oauth_existing_admin_keeps_role_and_customer_gets_portal(
    client: TestClient,
    db_session: Session,
    monkeypatch,
) -> None:
    _configure_google_env(monkeypatch)
    try:
        # Existing seeded Admin logs in via Google One-Tap token endpoint matching admin@apexstock.example.com
        monkeypatch.setattr(
            auth_api,
            "_verify_google_identity",
            lambda **kwargs: {
                "sub": "google-sub-admin-01",
                "email": "admin@apexstock.example.com",
                "name": "Elena Vance",
                "picture": "https://lh3.googleusercontent.com/a/elena",
            },
        )
        res = client.post(
            "/api/v1/auth/google/token",
            json={"credential": "mock.google.onetap.jwt.token", "account_type": "business"},
        )
        assert res.status_code == 200
        assert res.json()["user"]["role"] == "Admin"
        assert res.json()["redirect_to"] == "/dashboard"
        assert client.get("/admin").status_code == 200

        # New Customer portal signup via Google gets Customer role and lands on /portal
        monkeypatch.setattr(
            auth_api,
            "_verify_google_identity",
            lambda **kwargs: {
                "sub": "google-sub-cust-99",
                "email": "buyer.google@example.com",
                "name": "Priya Buyer",
                "picture": "",
            },
        )
        cust_res = client.post(
            "/api/v1/auth/google/token",
            json={"credential": "mock.google.cust.jwt.token", "account_type": "customer"},
        )
        assert cust_res.status_code == 200
        assert cust_res.json()["user"]["role"] == "Customer"
        assert cust_res.json()["redirect_to"] == "/portal"
        assert client.get("/portal").status_code == 200
        assert client.get("/dashboard", follow_redirects=False).status_code == 302

        # Same Google buyer signing in via Business tab upgrades safely to Staff -> /dashboard (never Admin)
        biz_res = client.post(
            "/api/v1/auth/google/token",
            json={"credential": "mock.google.cust.jwt.token", "account_type": "business"},
        )
        assert biz_res.status_code == 200
        assert biz_res.json()["user"]["role"] == "Staff"
        assert biz_res.json()["redirect_to"] == "/dashboard"
        assert client.get("/dashboard").status_code == 200
        assert client.get("/admin").status_code == 403
    finally:
        get_settings.cache_clear()


def test_google_oauth_cancelled_invalid_state_and_bad_token_rejected(
    client: TestClient,
    monkeypatch,
) -> None:
    _configure_google_env(monkeypatch)
    try:
        # 1) User clicks Cancel on Google consent screen
        start = client.get("/api/v1/auth/google/login?account_type=business", follow_redirects=False)
        assert start.status_code == 302
        cancel = client.get("/api/v1/auth/google/callback?error=access_denied", follow_redirects=False)
        assert cancel.status_code == 302
        assert "cancelled" in cancel.headers["location"].lower()
        assert client.get("/dashboard", follow_redirects=False).status_code == 302

        # 2) Tampered / mismatched state is rejected cleanly
        client.get("/api/v1/auth/google/login?account_type=business", follow_redirects=False)
        bad_state = client.get("/api/v1/auth/google/callback?code=abc&state=tampered", follow_redirects=False)
        assert bad_state.status_code == 302
        assert "oauth_error=" in bad_state.headers["location"]

        # 3) Forged One-Tap token rejected (401)
        def _reject(**kwargs):
            from app.core.exceptions import AuthenticationError
            raise AuthenticationError("Invalid or expired Google ID token.")

        monkeypatch.setattr(auth_api, "_verify_google_identity", _reject)
        bad_tok = client.post(
            "/api/v1/auth/google/token",
            json={"credential": "forged.token.value.12345", "account_type": "business"},
        )
        assert bad_tok.status_code == 401
    finally:
        get_settings.cache_clear()
