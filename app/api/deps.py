"""FastAPI dependencies for session authentication, CSRF protection, and RBAC."""

from collections.abc import Callable
from typing import Any

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.logging_config import get_logger
from app.core.security import decode_session_token, verify_csrf_tokens
from app.db.session import get_db
from app.models.user import User, UserRole
from app.services.auth_service import record_audit_log

logger = get_logger(__name__)


def get_tenant_org_id(user: User) -> int | None:
    """Return the active tenant organization_id for isolation (None for Super Admin)."""
    if user.role == UserRole.SUPER_ADMIN:
        return None
    return user.organization_id


def get_client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def get_session_payload(request: Request) -> dict[str, Any] | None:
    settings = get_settings()
    token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    if not token:
        return None
    return decode_session_token(token)


def get_optional_user(
    request: Request,
    db: Session = Depends(get_db),
) -> tuple[User | None, str | None]:
    """Return (User, csrf_token) if a valid session cookie is present, else (None, None)."""
    session_data = get_session_payload(request)
    if not session_data:
        return None, None
    user_id = session_data.get("uid")
    if not isinstance(user_id, int):
        return None, None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None, None
    return user, session_data.get("csrf")


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    """Require an authenticated active user."""
    user, csrf = get_optional_user(request, db)
    if user is None:
        raise AuthenticationError("Authentication required. Please sign in.")
    request.state.csrf_token = csrf
    return user


def verify_csrf(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    """Validate session-bound X-CSRF-Token on state-changing API requests."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        expected = getattr(request.state, "csrf_token", None)
        provided = request.headers.get("X-CSRF-Token")
        if not verify_csrf_tokens(expected, provided):
            ip = get_client_ip(request)
            record_audit_log(
                db,
                action="CSRF_VALIDATION_FAILED",
                resource_type="security",
                details=f"Invalid or missing CSRF token on {request.method} {request.url.path}",
                user=current_user,
                ip_address=ip,
            )
            db.commit()
            logger.warning(
                "CSRF validation failed",
                extra={"user_id": current_user.id, "path": request.url.path, "ip_address": ip},
            )
            raise AuthorizationError("Invalid or missing CSRF token.")
    return current_user


def require_roles(*allowed_roles: UserRole, check_csrf: bool = True) -> Callable[..., User]:
    """Dependency factory enforcing RBAC roles, tenant suspension check, and logging unauthorized attempts."""

    def _dependency(
        request: Request,
        db: Session = Depends(get_db),
        current_user: User = Depends(verify_csrf if check_csrf else get_current_user),
    ) -> User:
        if (
            current_user.role != UserRole.SUPER_ADMIN
            and current_user.organization is not None
            and current_user.organization.subscription_status == "Suspended"
        ):
            raise AuthorizationError("Organization workspace is suspended. Contact an administrator.")

        if current_user.role not in allowed_roles:
            ip = get_client_ip(request)
            allowed_str = ", ".join(r.value for r in allowed_roles)
            record_audit_log(
                db,
                action="UNAUTHORIZED_ACCESS",
                resource_type="rbac",
                details=(
                    f"Role '{current_user.role.value}' denied access to {request.method} "
                    f"{request.url.path} (requires: {allowed_str})"
                ),
                user=current_user,
                ip_address=ip,
            )
            db.commit()
            logger.warning(
                "Unauthorized RBAC access attempt",
                extra={
                    "user_id": current_user.id,
                    "role": current_user.role.value,
                    "path": request.url.path,
                    "ip_address": ip,
                },
            )
            raise AuthorizationError(
                f"Access denied. Required role: {allowed_str}."
            )
        return current_user

    return _dependency


def require_permission(permission_key: str, *, check_csrf: bool = True) -> Callable[..., User]:
    """Dependency factory enforcing granular per-user capability permissions."""

    def _dependency(
        request: Request,
        db: Session = Depends(get_db),
        current_user: User = Depends(verify_csrf if check_csrf else get_current_user),
    ) -> User:
        if (
            current_user.role != UserRole.SUPER_ADMIN
            and current_user.organization is not None
            and current_user.organization.subscription_status == "Suspended"
        ):
            raise AuthorizationError("Organization workspace is suspended. Contact an administrator.")

        if not current_user.permissions.get(permission_key, False):
            ip = get_client_ip(request)
            record_audit_log(
                db,
                action="PERMISSION_DENIED",
                resource_type="rbac",
                details=f"Missing permission '{permission_key}' on {request.method} {request.url.path}",
                user=current_user,
                ip_address=ip,
            )
            db.commit()
            raise AuthorizationError(f"Permission '{permission_key}' is required for this action.")
        return current_user

    return _dependency
