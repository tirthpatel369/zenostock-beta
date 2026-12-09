"""Security primitives: Argon2id password hashing, signed sessions, CSRF, TOTP 2FA, and RBAC."""

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.core.config import get_settings

_password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Check whether a stored Argon2 hash should be upgraded."""
    try:
        return _password_hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def _get_serializer() -> URLSafeTimedSerializer:
    settings = get_settings()
    return URLSafeTimedSerializer(secret_key=settings.SECRET_KEY, salt="ims-session-v1")


def create_session_token(user_id: int, role: str, csrf_token: str | None = None) -> tuple[str, str]:
    """Create a signed session cookie value bound to a CSRF token."""
    csrf = csrf_token or secrets.token_urlsafe(32)
    payload = {
        "uid": user_id,
        "role": role,
        "csrf": csrf,
        "nonce": secrets.token_hex(8),
    }
    token = _get_serializer().dumps(payload)
    return token, csrf


def decode_session_token(token: str) -> dict[str, Any] | None:
    """Decode and validate a signed session token, returning None if invalid or expired."""
    settings = get_settings()
    try:
        data = _get_serializer().loads(token, max_age=settings.SESSION_MAX_AGE_SECONDS)
        if not isinstance(data, dict) or "uid" not in data or "csrf" not in data:
            return None
        return data
    except (BadSignature, SignatureExpired):
        return None


def verify_csrf_tokens(expected: str | None, provided: str | None) -> bool:
    """Constant-time comparison of session-bound CSRF token vs request header/form token."""
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


# ---------- Pure-Python RFC-6238 TOTP Two-Factor Authentication ----------

def generate_totp_secret() -> str:
    """Generate a base32-encoded 160-bit secret compatible with authenticator apps."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def build_totp_uri(secret: str, account_name: str, issuer: str = "ZenoStock IMS") -> str:
    label = quote(f"{issuer}:{account_name}")
    iss = quote(issuer)
    return f"otpauth://totp/{label}?secret={secret}&issuer={iss}&algorithm=SHA1&digits=6&period=30"


def _totp_at_counter(secret: str, counter: int) -> str:
    padded = secret.strip().upper().replace(" ", "")
    missing_padding = len(padded) % 8
    if missing_padding:
        padded += "=" * (8 - missing_padding)
    key = base64.b32decode(padded, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{code_int % 1_000_000:06d}"


def current_totp_code(secret: str, timestamp: float | None = None) -> str:
    """Compute the current 6-digit TOTP code for a base32 secret."""
    ts = int(timestamp if timestamp is not None else time.time())
    return _totp_at_counter(secret, ts // 30)


def verify_totp_code(secret: str | None, code: str | None, window: int = 1) -> bool:
    """Verify a 6-digit TOTP code within +/- `window` 30-second steps."""
    if not secret or not code:
        return False
    cleaned = code.strip().replace(" ", "")
    if not cleaned.isdigit() or len(cleaned) != 6:
        return False
    step = int(time.time()) // 30
    for offset in range(-window, window + 1):
        try:
            expected = _totp_at_counter(secret, step + offset)
        except Exception:
            return False
        if hmac.compare_digest(expected, cleaned):
            return True
    return False


# ---------- Granular Role & User Permission Matrix ----------

PERMISSION_KEYS: tuple[str, ...] = (
    "view_inventory",
    "add_inventory",
    "edit_inventory",
    "delete_inventory",
    "issue_stock",
    "return_stock",
    "export_data",
    "manage_warehouses",
    "manage_users",
)

DEFAULT_ROLE_PERMISSIONS: dict[str, dict[str, bool]] = {
    "Super Admin": {k: True for k in PERMISSION_KEYS},
    "Business Owner": {k: True for k in PERMISSION_KEYS},
    "Admin": {k: True for k in PERMISSION_KEYS},
    "Manager": {k: (k != "manage_users") for k in PERMISSION_KEYS},
    "Staff": {
        "view_inventory": True,
        "add_inventory": False,
        "edit_inventory": False,
        "delete_inventory": False,
        "issue_stock": True,
        "return_stock": True,
        "export_data": True,
        "manage_warehouses": False,
        "manage_users": False,
    },
    "Auditor": {
        "view_inventory": True,
        "add_inventory": False,
        "edit_inventory": False,
        "delete_inventory": False,
        "issue_stock": False,
        "return_stock": False,
        "export_data": True,
        "manage_warehouses": False,
        "manage_users": False,
    },
    "Customer": {k: False for k in PERMISSION_KEYS},
}


def resolve_user_permissions(role_value: str, permissions_json: str | None = None) -> dict[str, bool]:
    base = dict(DEFAULT_ROLE_PERMISSIONS.get(role_value, DEFAULT_ROLE_PERMISSIONS["Staff"]))
    if role_value == "Customer":
        return base
    if permissions_json:
        try:
            overrides = json.loads(permissions_json)
            if isinstance(overrides, dict):
                for key in PERMISSION_KEYS:
                    if isinstance(overrides.get(key), bool):
                        base[key] = overrides[key]
        except ValueError:
            pass
    return base
