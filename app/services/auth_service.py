"""Authentication, user management, and immutable audit logging services."""

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.core.logging_config import get_logger
from app.core.security import hash_password, needs_rehash, verify_password
from app.db.base import utc_now
from app.models.settings import SystemSetting
from app.models.user import AuditLog, User, UserRole
from app.schemas.auth import RegisterRequest, UserCreate, UserUpdate

logger = get_logger(__name__)


def record_audit_log(
    db: Session,
    *,
    action: str,
    resource_type: str,
    details: str,
    user: User | None = None,
    username_override: str | None = None,
    resource_id: str | int | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """Persist an audit trail entry and emit a structured log record."""
    uname = user.username if user else (username_override or "anonymous")
    entry = AuditLog(
        user_id=user.id if user else None,
        username=uname,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        details=details,
        ip_address=ip_address,
    )
    db.add(entry)
    logger.info(
        "Audit event recorded",
        extra={
            "audit_action": action,
            "resource_type": resource_type,
            "resource_id": entry.resource_id,
            "actor_username": uname,
            "actor_user_id": user.id if user else None,
            "ip_address": ip_address,
        },
    )
    return entry


def authenticate_user(
    db: Session,
    username: str,
    password: str,
    ip_address: str | None = None,
) -> User:
    """Validate credentials (username or email) and update last login timestamp."""
    normalized = username.strip().lower()
    try:
        user = db.scalar(
            select(User).where(
                or_(
                    func.lower(User.username) == normalized,
                    func.lower(User.email) == normalized,
                )
            )
        )
        if user is None or not verify_password(password, user.password_hash):
            record_audit_log(
                db,
                action="LOGIN_FAILED",
                resource_type="auth",
                details=f"Invalid credentials for username '{normalized}'",
                username_override=normalized,
                ip_address=ip_address,
            )
            db.commit()
            logger.warning(
                "Failed login attempt",
                extra={"username": normalized, "ip_address": ip_address},
            )
            raise AuthenticationError("Invalid username or password.")

        if not user.is_active:
            record_audit_log(
                db,
                action="LOGIN_BLOCKED_INACTIVE",
                resource_type="auth",
                details="Inactive user attempted login",
                user=user,
                resource_id=user.id,
                ip_address=ip_address,
            )
            db.commit()
            raise AuthenticationError("This account has been deactivated. Contact an administrator.")

        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        user.last_login_at = utc_now()
        record_audit_log(
            db,
            action="USER_LOGIN",
            resource_type="auth",
            details=f"User '{user.username}' signed in with role {user.role.value}",
            user=user,
            resource_id=user.id,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(user)
        return user
    except AuthenticationError:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Database error during authentication")
        raise RuntimeError("Authentication failed due to a database error.") from exc


def list_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(User.id.asc())).all())


def get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError(f"User #{user_id} not found.")
    return user


def create_user(
    db: Session,
    payload: UserCreate,
    actor: User | None = None,
    ip_address: str | None = None,
) -> User:
    try:
        user = User(
            username=payload.username,
            email=payload.email.lower(),
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
            role=payload.role,
            is_active=payload.is_active,
        )
        db.add(user)
        db.flush()
        record_audit_log(
            db,
            action="USER_CREATED",
            resource_type="user",
            resource_id=user.id,
            details=f"Created user '{user.username}' with role {user.role.value}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(user)
        return user
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Username or email already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to create user")
        raise RuntimeError("Database error creating user.") from exc


def update_user(
    db: Session,
    user_id: int,
    payload: UserUpdate,
    actor: User,
    ip_address: str | None = None,
) -> User:
    user = get_user(db, user_id)
    try:
        if user.id == actor.id and payload.is_active is False:
            raise ValidationError("You cannot deactivate your own active Admin account.")

        if (
            user.role == UserRole.ADMIN
            and (payload.is_active is False or (payload.role is not None and payload.role != UserRole.ADMIN))
        ):
            active_admins = db.scalar(
                select(func.count(User.id)).where(
                    User.role == UserRole.ADMIN,
                    User.is_active.is_(True),
                )
            )
            if (active_admins or 0) <= 1 and user.is_active:
                raise ValidationError("Cannot remove or deactivate the last active Administrator.")

        changes: list[str] = []
        if payload.email is not None:
            user.email = payload.email.lower()
            changes.append("email")
        if payload.full_name is not None:
            user.full_name = payload.full_name.strip()
            changes.append("full_name")
        if payload.role is not None:
            user.role = payload.role
            changes.append(f"role={payload.role.value}")
        if payload.is_active is not None:
            user.is_active = payload.is_active
            changes.append(f"is_active={payload.is_active}")
        if payload.password is not None:
            user.password_hash = hash_password(payload.password)
            changes.append("password_reset")

        record_audit_log(
            db,
            action="USER_UPDATED",
            resource_type="user",
            resource_id=user.id,
            details=f"Updated '{user.username}': {', '.join(changes) or 'no changes'}",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(user)
        return user
    except (ValidationError, NotFoundError):
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Email already belongs to another user.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to update user")
        raise RuntimeError("Database error updating user.") from exc


def delete_user(
    db: Session,
    user_id: int,
    actor: User,
    ip_address: str | None = None,
) -> None:
    user = get_user(db, user_id)
    if user.id == actor.id:
        raise ValidationError("You cannot delete your own account while signed in.")

    if user.role == UserRole.ADMIN and user.is_active:
        active_admins = db.scalar(
            select(func.count(User.id)).where(
                User.role == UserRole.ADMIN,
                User.is_active.is_(True),
            )
        )
        if (active_admins or 0) <= 1:
            raise ValidationError("Cannot delete the last active Administrator.")

    try:
        username = user.username
        db.delete(user)
        record_audit_log(
            db,
            action="USER_DELETED",
            resource_type="user",
            resource_id=user_id,
            details=f"Deleted user '{username}'",
            user=actor,
            ip_address=ip_address,
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to delete user")
        raise RuntimeError("Database error deleting user.") from exc


def register_workspace_user(
    db: Session,
    payload: RegisterRequest,
    ip_address: str | None = None,
) -> User:
    """Self-service registration for either Business (Manager) or Customer (Buyer Portal) accounts."""
    email = payload.email.lower().strip()
    if payload.account_type == "business" and len(payload.company_name.strip()) < 2:
        raise ValidationError("Company / Store Name is required for Business accounts.")

    base_username = email.split("@")[0].replace("+", "_")[:48]
    username = base_username
    suffix = 1
    while db.scalar(select(User.id).where(User.username == username)) is not None:
        suffix += 1
        username = f"{base_username[:42]}_{suffix}"

    assigned_role = UserRole.CUSTOMER if payload.account_type == "customer" else UserRole.MANAGER
    org_label = payload.company_name.strip() or f"Customer ({payload.full_name.strip()})"

    try:
        user = User(
            username=username,
            email=email,
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
            role=assigned_role,
            is_active=True,
            last_login_at=utc_now(),
        )
        db.add(user)
        db.flush()

        if payload.account_type == "business":
            for k, v, desc in [
                ("company_name", payload.company_name.strip(), "Organization display name"),
                ("gst_state_code", payload.gst_state_code.strip(), "GST state code"),
                ("company_state", f"{payload.state.strip()}, {payload.country.strip()}", "Registered state and country"),
            ]:
                existing = db.scalar(select(SystemSetting).where(SystemSetting.key == k))
                if existing is None:
                    db.add(SystemSetting(key=k, value=v, description=desc))

        record_audit_log(
            db,
            action="USER_REGISTERED",
            resource_type="auth",
            resource_id=user.id,
            details=f"Registered {payload.account_type} user '{user.username}' ({org_label}, {payload.state} [{payload.gst_state_code}])",
            user=user,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(user)
        return user
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("An account with this email address already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to register user")
        raise RuntimeError("Database error during registration.") from exc
