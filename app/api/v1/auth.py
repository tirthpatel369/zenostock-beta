"""Authentication and Admin user management API endpoints."""

import base64
import hashlib
import hmac
import secrets
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_user, get_tenant_org_id, require_roles, verify_csrf
from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, ConflictError, ValidationError
from app.core.security import create_session_token
from app.db.session import get_db
from app.models.user import PRIVILEGED_ADMIN_ROLES, User, UserRole
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    GoogleTokenLoginRequest,
    LoginRequest,
    ProfileUpdateRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TotpVerifyRequest,
    UserCreate,
    UserOut,
    UserUpdate,
    VerifyEmailRequest,
)
from app.services import auth_service

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
OAUTH_STATE_COOKIE = "zeno_oauth_state"

router = APIRouter(tags=["Authentication & Users"])


@router.post("/auth/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict:
    """Authenticate user and issue an HttpOnly signed session cookie + CSRF token."""
    settings = get_settings()
    ip = get_client_ip(request)
    user = auth_service.authenticate_user(
        db,
        payload.username,
        payload.password,
        totp_code=payload.totp_code,
        ip_address=ip,
    )
    session_token, csrf_token = create_session_token(user.id, user.role.value)
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=session_token,
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.SESSION_COOKIE_SECURE,
        path="/",
    )
    return {
        "message": "Signed in successfully.",
        "csrf_token": csrf_token,
        "redirect_to": "/portal" if user.role == UserRole.CUSTOMER else "/dashboard",
        "user": UserOut.model_validate(user),
    }


@router.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict:
    """Self-service registration issuing an authenticated session cookie + CSRF token."""
    settings = get_settings()
    ip = get_client_ip(request)
    user = auth_service.register_workspace_user(db, payload, ip_address=ip)
    session_token, csrf_token = create_session_token(user.id, user.role.value)
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=session_token,
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.SESSION_COOKIE_SECURE,
        path="/",
    )
    return {
        "message": "Account registered successfully. Please verify your email.",
        "csrf_token": csrf_token,
        "redirect_to": "/portal" if user.role == UserRole.CUSTOMER else "/dashboard",
        "verification_pending": not user.email_verified,
        "verification_token": user.verification_token,
        "user": UserOut.model_validate(user),
    }


@router.post("/auth/verify-email")
def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    user = auth_service.verify_user_email_token(db, token=payload.token, ip_address=get_client_ip(request))
    return {"message": "Email verified successfully.", "email": user.email}


@router.post("/auth/forgot-password")
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    auth_service.create_password_reset_token(db, email=payload.email, ip_address=get_client_ip(request))
    return {
        "message": "If an account exists for that email, a password reset token has been generated. Contact your administrator or enter your reset token below.",
    }


@router.post("/auth/reset-password")
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    auth_service.complete_password_reset(
        db,
        token=payload.token,
        new_password=payload.new_password,
        ip_address=get_client_ip(request),
    )
    return {"message": "Password reset complete. You may now sign in."}


@router.post("/auth/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            UserRole.SUPER_ADMIN,
            UserRole.BUSINESS_OWNER,
            UserRole.ADMIN,
            UserRole.MANAGER,
            UserRole.STAFF,
            UserRole.AUDITOR,
            UserRole.CUSTOMER,
        )
    ),
) -> dict:
    """Clear the active session cookie."""
    settings = get_settings()
    auth_service.record_audit_log(
        db,
        action="USER_LOGOUT",
        resource_type="auth",
        details=f"User '{current_user.username}' signed out",
        user=current_user,
        ip_address=get_client_ip(request),
    )
    db.commit()
    response.delete_cookie(key=settings.SESSION_COOKIE_NAME, path="/")
    return {"message": "Signed out successfully."}


@router.get("/auth/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.patch("/auth/profile", response_model=UserOut)
def update_my_profile(
    payload: ProfileUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(verify_csrf),
) -> User:
    """Update the signed-in user's name, email, or profile picture."""
    if payload.full_name is not None:
        current_user.full_name = payload.full_name.strip()
    if payload.email is not None:
        new_email = str(payload.email).strip().lower()
        existing = db.scalar(select(User).where(User.email == new_email, User.id != current_user.id))
        if existing is not None:
            raise ConflictError("Another account is already using that email address.")
        current_user.email = new_email
    if payload.avatar_url is not None:
        av = payload.avatar_url.strip()
        if av and not (
            av.startswith(("https://", "http://", "/", "data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,", "data:image/svg+xml;"))
        ):
            raise ValidationError("Avatar URL must be a safe http(s) URL, relative image path, or PNG/JPEG/WEBP/SVG data image.")
        current_user.avatar_url = av

    auth_service.record_audit_log(
        db,
        action="PROFILE_UPDATED",
        resource_type="user",
        resource_id=current_user.id,
        details=f"User '{current_user.username}' updated account profile details",
        user=current_user,
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.refresh(current_user)
    return current_user


@router.post("/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(verify_csrf),
) -> dict:
    auth_service.change_user_password(
        db,
        current_user,
        payload.current_password,
        payload.new_password,
        ip_address=get_client_ip(request),
    )
    return {"message": "Password updated successfully."}


@router.post("/auth/2fa/setup")
def setup_2fa(
    db: Session = Depends(get_db),
    current_user: User = Depends(verify_csrf),
) -> dict:
    return auth_service.setup_user_totp(db, current_user)


@router.post("/auth/2fa/enable", response_model=UserOut)
def enable_2fa(
    payload: TotpVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(verify_csrf),
) -> User:
    return auth_service.enable_user_totp(db, current_user, payload.code, ip_address=get_client_ip(request))


@router.post("/auth/2fa/disable", response_model=UserOut)
def disable_2fa(
    payload: TotpVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(verify_csrf),
) -> User:
    return auth_service.disable_user_totp(db, current_user, payload.code, ip_address=get_client_ip(request))


# ---------- Google OAuth 2.0 / OpenID Connect ----------


def _oauth_state_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key=get_settings().SECRET_KEY, salt="ims-google-oauth-v1")


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _resolve_google_redirect_uri(request: Request) -> str:
    configured = get_settings().GOOGLE_REDIRECT_URI.strip()
    if configured:
        return configured
    callback_url = str(request.url_for("google_oauth_callback"))
    forwarded_proto = request.headers.get("x-forwarded-proto")
    if forwarded_proto == "https" and callback_url.startswith("http://"):
        callback_url = "https://" + callback_url[len("http://"):]
    return callback_url


def _exchange_google_code(
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
) -> dict:
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
        )
    if resp.status_code != 200:
        raise AuthenticationError("Google token exchange failed or authorization expired.")
    return resp.json()


def _verify_google_identity(
    *,
    id_token: str,
    expected_client_id: str,
    access_token: str | None = None,
) -> dict[str, str]:
    with httpx.Client(timeout=10.0) as client:
        info_resp = client.get(GOOGLE_TOKENINFO_URL, params={"id_token": id_token})
        if info_resp.status_code != 200:
            raise AuthenticationError("Invalid or expired Google ID token.")
        claims = info_resp.json()

        if claims.get("aud") != expected_client_id:
            raise AuthenticationError("Google token audience mismatch.")
        if claims.get("iss") not in {"accounts.google.com", "https://accounts.google.com"}:
            raise AuthenticationError("Untrusted Google token issuer.")
        if str(claims.get("email_verified", "")).lower() != "true":
            raise AuthenticationError("Google account email is not verified.")

        profile: dict = {}
        if access_token:
            u_resp = client.get(GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
            if u_resp.status_code == 200:
                profile = u_resp.json()

    sub = str(claims.get("sub") or profile.get("sub") or "").strip()
    email = str(claims.get("email") or profile.get("email") or "").strip().lower()
    name = str(profile.get("name") or claims.get("name") or "").strip()
    picture = str(profile.get("picture") or claims.get("picture") or "").strip()
    if not sub or not email:
        raise AuthenticationError("Google did not return a verified user profile.")
    return {"sub": sub, "email": email, "name": name, "picture": picture}


def _oauth_error_redirect(message: str, *, mode: str = "login", account_type: str = "business") -> RedirectResponse:
    path = "/register" if mode == "register" else "/login"
    acct = "customer" if account_type == "customer" else "business"
    resp = RedirectResponse(url=f"{path}?type={acct}&oauth_error={quote(message)}", status_code=302)
    resp.delete_cookie(key=OAUTH_STATE_COOKIE, path="/")
    return resp


@router.get("/auth/google/login", name="google_oauth_login")
def google_oauth_login(
    request: Request,
    account_type: str = Query(default="business"),
    mode: str = Query(default="login"),
) -> RedirectResponse:
    """Begin OAuth 2.0 Authorization Code + PKCE flow with Google."""
    settings = get_settings()
    acct = "customer" if account_type == "customer" else "business"
    ret_mode = "register" if mode == "register" else "login"

    if not settings.GOOGLE_CLIENT_ID.strip() or not settings.GOOGLE_CLIENT_SECRET.strip():
        return _oauth_error_redirect(
            "Google Sign-In is not configured yet. Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env.",
            mode=ret_mode,
            account_type=acct,
        )

    state = secrets.token_urlsafe(24)
    verifier, challenge = _pkce_pair()
    redirect_uri = _resolve_google_redirect_uri(request)
    signed_state = _oauth_state_serializer().dumps(
        {
            "state": state,
            "verifier": verifier,
            "account_type": acct,
            "mode": ret_mode,
            "redirect_uri": redirect_uri,
        }
    )

    params = urlencode(
        {
            "client_id": settings.GOOGLE_CLIENT_ID.strip(),
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
            "access_type": "online",
        }
    )
    resp = RedirectResponse(url=f"{GOOGLE_AUTH_URL}?{params}", status_code=302)
    resp.set_cookie(
        key=OAUTH_STATE_COOKIE,
        value=signed_state,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="lax",
        max_age=600,
        path="/",
    )
    return resp


@router.get("/auth/google/callback", name="google_oauth_callback")
def google_oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Handle Google OAuth callback, verify token server-side, create session, and redirect."""
    settings = get_settings()
    raw_cookie = request.cookies.get(OAUTH_STATE_COOKIE)
    acct = "business"
    ret_mode = "login"

    if not raw_cookie:
        return _oauth_error_redirect("Google login session expired. Please try again.")

    try:
        state_data = _oauth_state_serializer().loads(raw_cookie, max_age=600)
        acct = state_data.get("account_type", "business")
        ret_mode = state_data.get("mode", "login")
    except (BadSignature, SignatureExpired):
        return _oauth_error_redirect("Invalid or expired Google login session. Please try again.")

    if error:
        msg = "Google sign-in was cancelled." if error == "access_denied" else f"Google authentication error: {error}"
        return _oauth_error_redirect(msg, mode=ret_mode, account_type=acct)

    if not code or not state or not hmac.compare_digest(state, str(state_data.get("state", ""))):
        return _oauth_error_redirect("OAuth state verification failed. Please try again.", mode=ret_mode, account_type=acct)

    if not settings.GOOGLE_CLIENT_ID.strip() or not settings.GOOGLE_CLIENT_SECRET.strip():
        return _oauth_error_redirect("Google OAuth credentials are missing on the server.", mode=ret_mode, account_type=acct)

    try:
        tokens = _exchange_google_code(
            code=code,
            code_verifier=str(state_data.get("verifier", "")),
            redirect_uri=str(state_data.get("redirect_uri") or _resolve_google_redirect_uri(request)),
            client_id=settings.GOOGLE_CLIENT_ID.strip(),
            client_secret=settings.GOOGLE_CLIENT_SECRET.strip(),
        )
        id_tok = str(tokens.get("id_token") or "")
        if not id_tok:
            raise AuthenticationError("Google did not return an ID token.")

        claims = _verify_google_identity(
            id_token=id_tok,
            expected_client_id=settings.GOOGLE_CLIENT_ID.strip(),
            access_token=tokens.get("access_token"),
        )
        user = auth_service.authenticate_or_create_google_user(
            db,
            google_sub=claims["sub"],
            email=claims["email"],
            full_name=claims["name"],
            avatar_url=claims["picture"],
            account_type=acct,
            ip_address=get_client_ip(request),
        )
    except AuthenticationError as exc:
        return _oauth_error_redirect(str(exc), mode=ret_mode, account_type=acct)
    except httpx.HTTPError:
        return _oauth_error_redirect("Unable to reach Google authentication service. Try again.", mode=ret_mode, account_type=acct)

    session_token, _ = create_session_token(user.id, user.role.value)
    target = "/portal" if user.role == UserRole.CUSTOMER else "/dashboard"
    resp = RedirectResponse(url=target, status_code=302)
    resp.delete_cookie(key=OAUTH_STATE_COOKIE, path="/")
    resp.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="lax",
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        path="/",
    )
    return resp


@router.post("/auth/google/token")
def google_onetap_token_login(
    payload: GoogleTokenLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict:
    """Verify Google Identity Services One-Tap credential JWT on the server and create a session."""
    settings = get_settings()
    if not settings.GOOGLE_CLIENT_ID.strip():
        raise AuthenticationError("Google Sign-In is not configured on this server.")
    try:
        claims = _verify_google_identity(
            id_token=payload.credential,
            expected_client_id=settings.GOOGLE_CLIENT_ID.strip(),
        )
    except httpx.HTTPError as exc:
        raise AuthenticationError("Unable to verify Google token with Google servers.") from exc

    user = auth_service.authenticate_or_create_google_user(
        db,
        google_sub=claims["sub"],
        email=claims["email"],
        full_name=claims["name"],
        avatar_url=claims["picture"],
        account_type=payload.account_type,
        ip_address=get_client_ip(request),
    )
    session_token, csrf_token = create_session_token(user.id, user.role.value)
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="lax",
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        path="/",
    )
    return {
        "user": UserOut.model_validate(user),
        "csrf_token": csrf_token,
        "redirect_to": "/portal" if user.role == UserRole.CUSTOMER else "/dashboard",
    }


@router.get("/users", response_model=list[UserOut])
def list_users(
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES, check_csrf=False)),
) -> list[User]:
    return auth_service.list_users(db, organization_id=get_tenant_org_id(admin))


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES)),
) -> User:
    return auth_service.create_user(db, payload, actor=admin, ip_address=get_client_ip(request))


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES)),
) -> User:
    return auth_service.update_user(db, user_id, payload, actor=admin, ip_address=get_client_ip(request))


@router.delete("/users/{user_id}", status_code=status.HTTP_200_OK)
def delete_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(*PRIVILEGED_ADMIN_ROLES)),
) -> dict:
    auth_service.delete_user(db, user_id, actor=admin, ip_address=get_client_ip(request))
    return {"message": f"User #{user_id} deleted."}
