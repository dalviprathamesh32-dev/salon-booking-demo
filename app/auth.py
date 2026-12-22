"""Password hashing (stdlib scrypt) and signed HttpOnly session cookie auth."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sys
import time

from fastapi import Depends, HTTPException, Request, status

from app.config import Settings

SESSION_COOKIE_NAME = "kora_admin_session"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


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


def verify_admin_credentials(settings: Settings, username: str, password: str) -> bool:
    """Check username and password using constant-time comparison."""
    user_ok = hmac.compare_digest(username.strip(), settings.admin_username)
    if settings.admin_password_hash:
        pass_ok = verify_password(password, settings.admin_password_hash)
    elif settings.admin_password:
        pass_ok = hmac.compare_digest(password, settings.admin_password)
    else:
        pass_ok = False
    return user_ok and pass_ok


def create_session_token(settings: Settings, username: str) -> str:
    """Create HMAC-SHA256 signed session token with issued/expiry timestamps."""
    now_ts = int(time.time())
    payload = {
        "sub": username,
        "iat": now_ts,
        "exp": now_ts + settings.session_ttl_seconds,
        "nonce": secrets.token_hex(8),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).rstrip(b"=").decode("ascii")
    sig = hmac.new(settings.session_secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"{payload_b64}.{sig_b64}"


def verify_session_token(settings: Settings, token: str | None) -> str | None:
    """Validate token signature and expiration; return username or None."""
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
        sub = payload.get("sub")
    except Exception:
        return None
    if exp < int(time.time()) or not isinstance(sub, str):
        return None
    if not hmac.compare_digest(sub, settings.admin_username):
        return None
    return sub


def get_settings_from_request(request: Request) -> Settings:
    return request.app.state.settings


def require_admin(request: Request, settings: Settings = Depends(get_settings_from_request)) -> str:
    """FastAPI dependency rejecting unauthenticated admin requests with 401."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    username = verify_session_token(settings, token)
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin login required.",
        )
    return username


def _cli() -> None:
    """Generate an ADMIN_PASSWORD_HASH via: python -m app.auth 'YourStrongPassword'"""
    if len(sys.argv) != 2 or not sys.argv[1]:
        print("Usage: python -m app.auth <password>", file=sys.stderr)
        sys.exit(2)
    print(hash_password(sys.argv[1]))


if __name__ == "__main__":
    _cli()
