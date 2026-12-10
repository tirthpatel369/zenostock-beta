"""Authentication and Admin user management API endpoints."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_user, get_tenant_org_id, require_roles, verify_csrf
from app.core.config import get_settings
from app.core.exceptions import ConflictError, ValidationError
from app.core.security import create_session_token
from app.db.session import get_db
from app.models.user import PRIVILEGED_ADMIN_ROLES, User, UserRole
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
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
