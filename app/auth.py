"""Password hashing (stdlib scrypt), RBAC permissions, and instant-revoke signed sessions."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import sys
import time
from typing import Any

from fastapi import Depends, HTTPException, Request, status

from app.config import Settings

SESSION_COOKIE_NAME = "kora_admin_session"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

VALID_ROLES = ("admin", "manager", "staff")

PERMISSIONS_BY_ROLE: dict[str, tuple[str, ...]] = {
    "admin": (),
    "manager": (
        "can_approve_leave",
        "can_reassign_bookings",
        "can_cancel_bookings",
    ),
    "staff": (
        "can_complete_own_booking",
        "can_request_leave",
    ),
}

DEFAULT_MANAGER_PERMISSIONS: dict[str, bool] = {
    perm: True for perm in PERMISSIONS_BY_ROLE["manager"]
}
DEFAULT_STAFF_PERMISSIONS: dict[str, bool] = {
    perm: True for perm in PERMISSIONS_BY_ROLE["staff"]
}


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Return encoded scrypt hash string: scrypt$n$r$p$salt_b64$hash_b64."""
    salt_bytes = salt if salt is not None else secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt_bytes,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt_bytes).decode("ascii")
    hash_b64 = base64.urlsafe_b64encode(derived).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${hash_b64}"


def verify_password(plain_password: str, encoded_hash: str) -> bool:
    """Verify plaintext password against encoded scrypt hash in constant time."""
    try:
        scheme, n_str, r_str, p_str, salt_b64, expected_b64 = encoded_hash.split("$")
        if scheme != "scrypt":
            return False
        salt_bytes = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
        expected = base64.urlsafe_b64decode(expected_b64.encode("ascii"))
        derived = hashlib.scrypt(
            plain_password.encode("utf-8"),
            salt=salt_bytes,
            n=int(n_str),
            r=int(r_str),
            p=int(p_str),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def parse_permissions(role: str, raw_json: str | dict[str, Any] | None) -> dict[str, bool]:
    """Normalize stored JSON permissions against the role's allowed permission keys."""
    if role == "admin":
        all_keys = PERMISSIONS_BY_ROLE["manager"] + PERMISSIONS_BY_ROLE["staff"]
        return {key: True for key in all_keys}
    allowed_keys = PERMISSIONS_BY_ROLE.get(role, ())
    parsed: dict[str, Any] = {}
    if isinstance(raw_json, dict):
        parsed = raw_json
    elif isinstance(raw_json, str) and raw_json.strip():
        try:
            loaded = json.loads(raw_json)
            if isinstance(loaded, dict):
                parsed = loaded
        except ValueError:
            parsed = {}
    return {key: bool(parsed.get(key, False)) for key in allowed_keys}


def has_permission(user: dict[str, Any], permission_name: str) -> bool:
    """Return True if admin or user explicitly holds the granted permission."""
    if user.get("role") == "admin":
        return True
    perms = user.get("permissions") or {}
    return bool(perms.get(permission_name, False))


def require_permission(user: dict[str, Any], permission_name: str, detail: str | None = None) -> None:
    if not has_permission(user, permission_name):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail or f"Missing required permission: {permission_name}.",
        )


def serialize_auth_user(row: sqlite3.Row) -> dict[str, Any]:
    role = str(row["role"])
    return {
        "id": int(row["id"]),
        "username": str(row["username"]),
        "display_name": str(row["display_name"]),
        "role": role,
        "staff_id": int(row["staff_id"]) if row["staff_id"] is not None else None,
        "is_active": bool(row["is_active"]),
        "permissions": parse_permissions(role, row["permissions_json"]),
        "token_version": int(row["token_version"]),
    }


def authenticate_user(conn: sqlite3.Connection, username: str, password: str) -> dict[str, Any] | None:
    """Authenticate an active user row in constant time; return safe user dict or None."""
    clean_username = username.strip()
    if not clean_username or not password:
        return None
    row = conn.execute(
        """
        SELECT id, username, password_hash, display_name, role, staff_id,
               is_active, permissions_json, token_version
        FROM users
        WHERE username = ?
        """,
        (clean_username,),
    ).fetchone()
    if row is None or not bool(row["is_active"]):
        # Dummy scrypt work to reduce user-enumeration timing gap
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, str(row["password_hash"])):
        return None
    return serialize_auth_user(row)


_DUMMY_HASH = hash_password("timing-dummy-never-matches-anything-982347!")


def create_session_token(
    settings: Settings,
    *,
    user_id: int,
    username: str,
    role: str,
    token_version: int,
) -> str:
    """Create HMAC-SHA256 signed session token bound to user_id, role, and token_version."""
    now_ts = int(time.time())
    payload = {
        "uid": int(user_id),
        "sub": str(username),
        "role": str(role),
        "tv": int(token_version),
        "iat": now_ts,
        "exp": now_ts + settings.session_ttl_seconds,
        "nonce": secrets.token_hex(8),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).rstrip(b"=").decode("ascii")
    sig = hmac.new(settings.session_secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"{payload_b64}.{sig_b64}"


def verify_session_token(settings: Settings, token: str | None) -> dict[str, Any] | None:
    """Validate token signature and expiry; return decoded payload dict or None."""
    if not token or "." not in token:
        return None
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(
        settings.session_secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    expected_b64 = base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode("ascii")
    if not hmac.compare_digest(sig_b64, expected_b64):
        return None
    try:
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        exp = int(payload.get("exp", 0))
        uid = int(payload.get("uid", 0))
        tv = int(payload.get("tv", 0))
        sub = payload.get("sub")
        role = payload.get("role")
    except Exception:
        return None
    if exp < int(time.time()) or uid <= 0 or tv <= 0:
        return None
    if not isinstance(sub, str) or role not in VALID_ROLES:
        return None
    return {"uid": uid, "sub": sub, "role": role, "tv": tv}


def get_settings_from_request(request: Request) -> Settings:
    return request.app.state.settings


def require_auth(request: Request, settings: Settings = Depends(get_settings_from_request)) -> dict[str, Any]:
    """Validate session cookie AND live DB user status/token_version (instant revocation)."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(settings, token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Login required.",
        )

    # Lazy import prevents circular import with app.db
    from app.db import connect_db, ensure_demo_reset_if_due

    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        row = conn.execute(
            """
            SELECT id, username, display_name, role, staff_id,
                   is_active, permissions_json, token_version
            FROM users
            WHERE id = ?
            """,
            (payload["uid"],),
        ).fetchone()
    finally:
        conn.close()

    if row is None or not bool(row["is_active"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or account disabled.",
        )
    if int(row["token_version"]) != int(payload["tv"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalidated. Please sign in again.",
        )
    if str(row["role"]) != str(payload["role"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Role changed. Please sign in again.",
        )
    return serialize_auth_user(row)


def require_roles(*allowed_roles: str):
    """Build a FastAPI dependency restricting an endpoint to specified roles."""
    allowed = set(allowed_roles)

    def _checker(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        if user["role"] not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return user

    return _checker


def require_admin(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    """Restrict endpoint strictly to Admin (owner)."""
    if user["role"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return user


def _cli() -> None:
    """Generate an ADMIN_PASSWORD_HASH via: python -m app.auth 'YourStrongPassword'"""
    if len(sys.argv) != 2 or not sys.argv[1]:
        print("Usage: python -m app.auth <password>", file=sys.stderr)
        sys.exit(2)
    print(hash_password(sys.argv[1]))


if __name__ == "__main__":
    _cli()
