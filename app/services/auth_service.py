"""Authentication, 2FA, lockout throttling, user management, and audit logging services."""

import json
import re
import secrets
from datetime import timedelta, timezone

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
from app.core.security import (
    PERMISSION_KEYS,
    build_totp_uri,
    generate_totp_secret,
    hash_password,
    needs_rehash,
    verify_password,
    verify_totp_code,
)
from app.db.base import utc_now
from app.models.enterprise import Organization, Warehouse
from app.models.settings import SystemSetting
from app.models.user import AuditLog, PRIVILEGED_ADMIN_ROLES, User, UserRole
from app.schemas.auth import RegisterRequest, UserCreate, UserUpdate

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15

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
    totp_code: str | None = None,
    ip_address: str | None = None,
) -> User:
    """Validate credentials, enforce brute-force lockout & 2FA, and log activity."""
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
        if user is not None and user.locked_until is not None:
            locked_at = user.locked_until
            if locked_at.tzinfo is None:
                locked_at = locked_at.replace(tzinfo=timezone.utc)
            if locked_at > utc_now():
                record_audit_log(
                    db,
                    action="LOGIN_BLOCKED_LOCKED",
                    resource_type="auth",
                    details=f"Locked account '{user.username}' attempted login",
                    user=user,
                    resource_id=user.id,
                    ip_address=ip_address,
                )
                db.commit()
                raise AuthenticationError(
                    "Account temporarily locked due to repeated failed attempts. Try again later or contact an administrator."
                )

        if user is None or not verify_password(password, user.password_hash):
            if user is not None:
                user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
                if user.failed_login_attempts >= MAX_FAILED_ATTEMPTS:
                    user.locked_until = utc_now() + timedelta(minutes=LOCKOUT_MINUTES)
                    record_audit_log(
                        db,
                        action="ACCOUNT_LOCKED",
                        resource_type="security",
                        details=f"Account '{user.username}' locked for {LOCKOUT_MINUTES}m after {user.failed_login_attempts} failed attempts",
                        user=user,
                        resource_id=user.id,
                        ip_address=ip_address,
                    )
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

        if user.totp_enabled:
            if not verify_totp_code(user.totp_secret, totp_code):
                record_audit_log(
                    db,
                    action="LOGIN_2FA_FAILED",
                    resource_type="security",
                    details=f"Invalid or missing 2FA code for '{user.username}'",
                    user=user,
                    resource_id=user.id,
                    ip_address=ip_address,
                )
                db.commit()
                msg = (
                    "Two-factor authentication code required."
                    if not totp_code
                    else "Invalid two-factor authentication code."
                )
                raise AuthenticationError(msg)

        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = utc_now()
        user.last_login_ip = ip_address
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


def list_users(db: Session, organization_id: int | None = None) -> list[User]:
    stmt = select(User).order_by(User.id.asc())
    if organization_id is not None:
        stmt = stmt.where(User.organization_id == organization_id)
    return list(db.scalars(stmt).all())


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
        default_org = db.scalar(select(Organization).order_by(Organization.id.asc()))
        org_id = actor.organization_id if (actor and actor.organization_id) else (default_org.id if default_org else None)
        user = User(
            username=payload.username,
            email=payload.email.lower(),
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
            role=payload.role,
            organization_id=org_id,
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
            user.role in PRIVILEGED_ADMIN_ROLES
            and (payload.is_active is False or (payload.role is not None and payload.role not in PRIVILEGED_ADMIN_ROLES))
        ):
            active_admins = db.scalar(
                select(func.count(User.id)).where(
                    User.role.in_(PRIVILEGED_ADMIN_ROLES),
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
        if payload.unlock_account:
            user.failed_login_attempts = 0
            user.locked_until = None
            changes.append("unlocked")
        if payload.permissions is not None:
            filtered = {k: bool(v) for k, v in payload.permissions.items() if k in PERMISSION_KEYS}
            user.permissions_json = json.dumps(filtered)
            changes.append("permissions_updated")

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
        org_id: int | None = None
        if payload.account_type == "business":
            raw_slug = re.sub(r"[^a-z0-9]+", "-", payload.company_name.lower()).strip("-") or "org"
            slug = f"{raw_slug[:50]}-{secrets.token_hex(3)}"
            org = Organization(
                name=payload.company_name.strip(),
                slug=slug,
                plan_tier="Trial",
                subscription_status="Trialing",
                max_users=15,
                max_skus=500,
                gstin="UNREGISTERED",
                state_code=payload.gst_state_code.strip() or "24",
                contact_email=email,
                trial_ends_at=utc_now() + timedelta(days=14),
            )
            db.add(org)
            db.flush()
            org_id = org.id
            db.add(
                Warehouse(
                    organization_id=org.id,
                    code=f"WH-{org.id}-MAIN",
                    name=f"{payload.company_name.strip()} Main Warehouse",
                    city=payload.state.strip(),
                    address=f"{payload.state.strip()}, {payload.country.strip()}",
                    is_active=True,
                )
            )

        verify_tok = secrets.token_urlsafe(24)
        user = User(
            username=username,
            email=email,
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
            role=assigned_role,
            organization_id=org_id,
            is_active=True,
            email_verified=False,
            verification_token=verify_tok,
            last_login_at=utc_now(),
            last_login_ip=ip_address,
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


def setup_user_totp(db: Session, user: User) -> dict[str, str]:
    secret = generate_totp_secret()
    user.totp_secret = secret
    user.totp_enabled = False
    db.commit()
    return {
        "secret": secret,
        "otpauth_uri": build_totp_uri(secret, user.email),
    }


def enable_user_totp(db: Session, user: User, code: str, ip_address: str | None = None) -> User:
    if not user.totp_secret or not verify_totp_code(user.totp_secret, code):
        raise ValidationError("Invalid 6-digit verification code. Confirm your authenticator clock and try again.")
    user.totp_enabled = True
    record_audit_log(
        db,
        action="USER_2FA_ENABLED",
        resource_type="security",
        resource_id=user.id,
        details=f"Enabled TOTP two-factor authentication for '{user.username}'",
        user=user,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)
    return user


def disable_user_totp(db: Session, user: User, code: str, ip_address: str | None = None) -> User:
    if user.totp_enabled and not verify_totp_code(user.totp_secret, code):
        raise ValidationError("Invalid 2FA verification code.")
    user.totp_enabled = False
    user.totp_secret = None
    record_audit_log(
        db,
        action="USER_2FA_DISABLED",
        resource_type="security",
        resource_id=user.id,
        details=f"Disabled TOTP two-factor authentication for '{user.username}'",
        user=user,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)
    return user


def change_user_password(
    db: Session,
    user: User,
    current_password: str,
    new_password: str,
    ip_address: str | None = None,
) -> None:
    if not verify_password(current_password, user.password_hash):
        raise AuthenticationError("Current password is incorrect.")
    if current_password == new_password:
        raise ValidationError("New password must differ from your current password.")
    user.password_hash = hash_password(new_password)
    record_audit_log(
        db,
        action="PASSWORD_CHANGED",
        resource_type="security",
        resource_id=user.id,
        details=f"User '{user.username}' updated account password",
        user=user,
        ip_address=ip_address,
    )
    db.commit()


def create_password_reset_token(
    db: Session,
    *,
    email: str,
    ip_address: str | None = None,
) -> User | None:
    normalized = email.strip().lower()
    user = db.scalar(select(User).where(func.lower(User.email) == normalized))
    if user is None:
        return None
    user.reset_token = secrets.token_urlsafe(24)
    user.reset_token_expires_at = utc_now() + timedelta(minutes=30)
    record_audit_log(
        db,
        action="PASSWORD_RESET_REQUESTED",
        resource_type="security",
        resource_id=user.id,
        details=f"Password reset token issued for '{user.username}'",
        user=user,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)
    return user


def complete_password_reset(
    db: Session,
    *,
    token: str,
    new_password: str,
    ip_address: str | None = None,
) -> User:
    user = db.scalar(select(User).where(User.reset_token == token.strip()))
    if user is None or user.reset_token_expires_at is None:
        raise ValidationError("Invalid or expired password reset token.")
    exp = user.reset_token_expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < utc_now():
        raise ValidationError("Password reset token has expired. Request a new one.")

    user.password_hash = hash_password(new_password)
    user.reset_token = None
    user.reset_token_expires_at = None
    user.failed_login_attempts = 0
    user.locked_until = None
    record_audit_log(
        db,
        action="PASSWORD_RESET_COMPLETED",
        resource_type="security",
        resource_id=user.id,
        details=f"Password reset completed for '{user.username}'",
        user=user,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)
    return user


def verify_user_email_token(db: Session, *, token: str, ip_address: str | None = None) -> User:
    user = db.scalar(select(User).where(User.verification_token == token.strip()))
    if user is None:
        raise ValidationError("Invalid or already-used email verification token.")
    user.email_verified = True
    user.verification_token = None
    record_audit_log(
        db,
        action="EMAIL_VERIFIED",
        resource_type="auth",
        resource_id=user.id,
        details=f"Verified email '{user.email}' for '{user.username}'",
        user=user,
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)
    return user


def _build_unique_username(db: Session, email: str) -> str:
    raw_prefix = re.sub(r"[^a-zA-Z0-9_.-]+", "_", email.split("@")[0]).strip("_.-") or "user"
    base_username = raw_prefix.lower()[:48]
    candidate = base_username
    suffix = 1
    while db.scalar(select(User.id).where(User.username == candidate)) is not None:
        suffix += 1
        candidate = f"{base_username[:42]}_{suffix}"
    return candidate


def authenticate_or_create_google_user(
    db: Session,
    *,
    google_sub: str,
    email: str,
    full_name: str,
    avatar_url: str = "",
    account_type: str = "business",
    ip_address: str | None = None,
) -> User:
    """Authenticate an existing account or provision a non-admin Staff/Customer account via Google OAuth."""
    sub = google_sub.strip()
    norm_email = email.strip().lower()
    if not sub or not norm_email:
        raise AuthenticationError("Google account did not provide a valid identifier and email.")

    safe_avatar = avatar_url.strip() if avatar_url and avatar_url.strip().startswith("https://") else ""
    display_name = (full_name or norm_email.split("@")[0]).strip()[:120]

    try:
        user = db.scalar(
            select(User).where(
                or_(
                    User.google_sub == sub,
                    func.lower(User.email) == norm_email,
                )
            )
        )

        if user is not None:
            if user.locked_until is not None:
                locked_at = user.locked_until
                if locked_at.tzinfo is None:
                    locked_at = locked_at.replace(tzinfo=timezone.utc)
                if locked_at > utc_now():
                    record_audit_log(
                        db,
                        action="LOGIN_BLOCKED_LOCKED",
                        resource_type="auth",
                        details=f"Locked account '{user.username}' attempted Google sign-in",
                        user=user,
                        resource_id=user.id,
                        ip_address=ip_address,
                    )
                    db.commit()
                    raise AuthenticationError(
                        "Account temporarily locked. Try again later or contact an administrator."
                    )

            if not user.is_active:
                record_audit_log(
                    db,
                    action="LOGIN_BLOCKED_INACTIVE",
                    resource_type="auth",
                    details="Inactive user attempted Google sign-in",
                    user=user,
                    resource_id=user.id,
                    ip_address=ip_address,
                )
                db.commit()
                raise AuthenticationError("This account has been deactivated. Contact an administrator.")

            if user.google_sub and user.google_sub != sub:
                record_audit_log(
                    db,
                    action="GOOGLE_OAUTH_MISMATCH",
                    resource_type="security",
                    details=f"Google subject mismatch for '{user.email}'",
                    user=user,
                    resource_id=user.id,
                    ip_address=ip_address,
                )
                db.commit()
                raise AuthenticationError("Google account mismatch for this email address.")

            if not user.google_sub:
                user.google_sub = sub
            if not user.email_verified:
                user.email_verified = True
            if safe_avatar and (not user.avatar_url or "googleusercontent.com" in user.avatar_url):
                user.avatar_url = safe_avatar

            # If a Google Customer account signs in via the Business workspace tab,
            # transition it safely to Staff (never Admin) so it enters /dashboard.
            if (
                account_type == "business"
                and user.auth_provider == "google"
                and user.role == UserRole.CUSTOMER
            ):
                default_org = db.scalar(select(Organization).order_by(Organization.id.asc()))
                user.role = UserRole.STAFF
                if user.organization_id is None and default_org is not None:
                    user.organization_id = default_org.id

            user.failed_login_attempts = 0
            user.locked_until = None
            user.last_login_at = utc_now()
            user.last_login_ip = ip_address

            record_audit_log(
                db,
                action="GOOGLE_OAUTH_LOGIN",
                resource_type="auth",
                resource_id=user.id,
                details=f"User '{user.username}' signed in with Google (role: {user.role.value})",
                user=user,
                ip_address=ip_address,
            )
            db.commit()
            db.refresh(user)
            return user

        # New user: never grant Admin privileges automatically
        default_org = db.scalar(select(Organization).order_by(Organization.id.asc()))
        assigned_role = UserRole.CUSTOMER if account_type == "customer" else UserRole.STAFF
        org_id = None if assigned_role == UserRole.CUSTOMER else (default_org.id if default_org else None)
        username = _build_unique_username(db, norm_email)

        user = User(
            username=username,
            email=norm_email,
            full_name=display_name,
            # Store an unguessable random Argon2id hash; never store or request Google passwords
            password_hash=hash_password(secrets.token_urlsafe(36)),
            role=assigned_role,
            organization_id=org_id,
            is_active=True,
            email_verified=True,
            auth_provider="google",
            google_sub=sub,
            avatar_url=safe_avatar,
            last_login_at=utc_now(),
            last_login_ip=ip_address,
        )
        db.add(user)
        db.flush()

        record_audit_log(
            db,
            action="GOOGLE_OAUTH_REGISTER",
            resource_type="auth",
            resource_id=user.id,
            details=f"Registered new Google user '{user.username}' with default role {user.role.value}",
            user=user,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(user)
        return user
    except AuthenticationError:
        raise
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("An account with this Google profile or email already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Database error during Google OAuth sign-in")
        raise RuntimeError("Authentication failed due to a database error.") from exc
