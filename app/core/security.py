"""Security primitives: Argon2id password hashing, signed sessions, and CSRF tokens."""

import hmac
import secrets
from typing import Any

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
