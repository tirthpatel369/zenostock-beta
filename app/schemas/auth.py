"""Pydantic schemas for authentication, registration, users, and audit logs."""

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.user import UserRole


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=4, max_length=128)
    totp_code: str | None = Field(default=None, max_length=12)


class RegisterRequest(BaseModel):
    account_type: Literal["business", "customer"] = "business"
    company_name: str = Field(default="", max_length=150)
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    phone: str = Field(..., min_length=6, max_length=30)
    password: str = Field(..., min_length=8, max_length=128)
    country: str = Field(default="India", min_length=2, max_length=80)
    state: str = Field(default="Gujarat", min_length=2, max_length=80)
    gst_state_code: str = Field(default="24", max_length=4)


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = UserRole.STAFF
    is_active: bool = True

    @field_validator("username")
    @classmethod
    def normalize_username(cls, v: str) -> str:
        return v.strip().lower()


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    role: UserRole | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    unlock_account: bool | None = None
    permissions: dict[str, bool] | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=4, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class TotpVerifyRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=12)


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    email: EmailStr | None = None
    avatar_url: str | None = Field(default=None, max_length=100000)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=128)


class GoogleTokenLoginRequest(BaseModel):
    credential: str = Field(..., min_length=16, max_length=8192)
    account_type: Literal["business", "customer"] = "business"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    full_name: str
    role: UserRole
    organization_id: int | None = None
    is_active: bool
    email_verified: bool = True
    auth_provider: str = "local"
    avatar_url: str = ""
    totp_enabled: bool = False
    failed_login_attempts: int = 0
    locked_until: datetime | None = None
    permissions: dict[str, bool] = {}
    last_login_ip: str | None = None
    last_login_at: datetime | None = None
    created_at: datetime


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None
    username: str
    action: str
    resource_type: str
    resource_id: str | None
    details: str
    ip_address: str | None
    created_at: datetime
