"""
Security utilities — JWT creation/verification and password hashing.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import bcrypt as _bcrypt
from jose import JWTError, jwt

from .config import settings


# ── Passwords ─────────────────────────────────────────────────────────────────

def hash_password(plain: str) -> str:
    return _bcrypt.hashpw(plain.encode(), _bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _bcrypt.checkpw(plain.encode(), hashed.encode())
    except Exception:
        return False


# ── JWT access tokens ─────────────────────────────────────────────────────────

def create_access_token(user_id: str, email: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.access_token_expire_minutes
    )
    payload: Dict[str, Any] = {
        "sub": user_id,
        "email": email,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "type": "access",
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def decode_access_token(token: str) -> Dict[str, Any]:
    """
    Decode and verify a JWT access token.
    Raises jose.JWTError on invalid / expired tokens.
    """
    payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
    if payload.get("type") != "access":
        raise JWTError("Not an access token")
    return payload


# ── Refresh tokens ────────────────────────────────────────────────────────────

def generate_refresh_token() -> str:
    """Generate a cryptographically random refresh token (URL-safe base64)."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """SHA-256 hash of the refresh token for storage. Not bcrypt — tokens are long enough."""
    return hashlib.sha256(token.encode()).hexdigest()


# ── Google OAuth state (CSRF protection) ─────────────────────────────────────

def generate_oauth_state() -> str:
    """Generate and sign an OAuth state parameter to prevent CSRF."""
    nonce = secrets.token_urlsafe(16)
    ts = str(int(datetime.now(timezone.utc).timestamp()))
    raw = f"{nonce}:{ts}"
    sig = hmac.new(settings.secret_key.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}:{sig}"


def verify_oauth_state(state: str, max_age_seconds: int = 600) -> bool:
    """Verify an OAuth state parameter. Returns False if tampered or expired."""
    try:
        parts = state.rsplit(":", 1)
        if len(parts) != 2:
            return False
        raw, received_sig = parts
        expected_sig = hmac.new(
            settings.secret_key.encode(), raw.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_sig, received_sig):
            return False
        # Check age
        _, ts_str = raw.rsplit(":", 1)
        ts = int(ts_str)
        age = int(datetime.now(timezone.utc).timestamp()) - ts
        return age <= max_age_seconds
    except Exception:
        return False
