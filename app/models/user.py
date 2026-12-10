"""User, role, and security audit log ORM models."""

import enum
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum as SAEnum, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.security import resolve_user_permissions
from app.db.base import Base, utc_now


class UserRole(str, enum.Enum):
    SUPER_ADMIN = "Super Admin"
    BUSINESS_OWNER = "Business Owner"
    ADMIN = "Admin"
    MANAGER = "Manager"
    STAFF = "Staff"
    AUDITOR = "Auditor"
    CUSTOMER = "Customer"


PRIVILEGED_ADMIN_ROLES = (UserRole.SUPER_ADMIN, UserRole.BUSINESS_OWNER, UserRole.ADMIN)
MANAGER_AND_ABOVE_ROLES = (*PRIVILEGED_ADMIN_ROLES, UserRole.MANAGER)
OPERATIONAL_ROLES = (*MANAGER_AND_ABOVE_ROLES, UserRole.STAFF)
INTERNAL_READ_ROLES = (*OPERATIONAL_ROLES, UserRole.AUDITOR)


class User(Base):
    """System user with role-based access control."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SAEnum(UserRole, name="user_role_enum", native_enum=False, length=30),
        nullable=False,
        default=UserRole.STAFF,
        index=True,
    )
    organization_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    permissions_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auth_provider: Mapped[str] = mapped_column(String(32), nullable=False, default="local")
    google_sub: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True, index=True)
    avatar_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    verification_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reset_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reset_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    stock_movements = relationship("StockMovement", back_populates="user")
    audit_logs = relationship("AuditLog", back_populates="user")
    organization = relationship("Organization", foreign_keys=[organization_id])

    @property
    def permissions(self) -> dict[str, bool]:
        return resolve_user_permissions(self.role.value, self.permissions_json)


class AuditLog(Base):
    """Immutable audit trail for authentication, authorization, and critical mutations."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    username: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    user = relationship("User", back_populates="audit_logs")

    __table_args__ = (
        Index("ix_audit_logs_created_action", "created_at", "action"),
    )
