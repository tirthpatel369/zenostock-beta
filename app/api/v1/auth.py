"""Authentication and Admin user management API endpoints."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_user, require_roles
from app.core.config import get_settings
from app.core.security import create_session_token
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.auth import LoginRequest, RegisterRequest, UserCreate, UserOut, UserUpdate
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
    user = auth_service.authenticate_user(db, payload.username, payload.password, ip_address=ip)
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
        "message": "Account registered successfully.",
        "csrf_token": csrf_token,
        "redirect_to": "/portal" if user.role == UserRole.CUSTOMER else "/dashboard",
        "user": UserOut.model_validate(user),
    }


@router.post("/auth/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER, UserRole.STAFF, UserRole.CUSTOMER)),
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


@router.get("/users", response_model=list[UserOut])
def list_users(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN, check_csrf=False)),
) -> list[User]:
    return auth_service.list_users(db)


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(UserRole.ADMIN)),
) -> User:
    return auth_service.create_user(db, payload, actor=admin, ip_address=get_client_ip(request))


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(UserRole.ADMIN)),
) -> User:
    return auth_service.update_user(db, user_id, payload, actor=admin, ip_address=get_client_ip(request))


@router.delete("/users/{user_id}", status_code=status.HTTP_200_OK)
def delete_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(UserRole.ADMIN)),
) -> dict:
    auth_service.delete_user(db, user_id, actor=admin, ip_address=get_client_ip(request))
    return {"message": f"User #{user_id} deleted."}
