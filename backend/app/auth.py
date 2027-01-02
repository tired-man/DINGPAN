"""Lightweight password access gate (enabled only when APP_ACCESS_PASSWORD is set)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import Request, WebSocket
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings

COOKIE_NAME = "dingpan_access_token"
TOKEN_TTL_SECONDS = 7 * 24 * 3600  # 7 days

PUBLIC_PATH_PREFIXES = (
    "/api/health",
    "/api/auth/",
    "/api/internal/cron/",
    "/docs",
    "/openapi.json",
    "/redoc",
)


def _signing_key() -> bytes:
    settings = get_settings()
    raw = f"{settings.app_secret_key}:{settings.app_access_password}"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def issue_access_token(ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    """Create an HMAC-SHA256 signed session token."""
    exp = int(time.time()) + ttl_seconds
    nonce = secrets.token_hex(8)
    payload = f"v1.{exp}.{nonce}"
    sig = hmac.new(_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_access_token(token: str | None) -> bool:
    """Verify an HMAC-SHA256 signed token against current password and expiration."""
    settings = get_settings()
    if not settings.auth_enabled:
        return True
    if not token:
        return False
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != "v1":
        return False
    payload = ".".join(parts[:3])
    provided_sig = parts[3]
    try:
        exp = int(parts[1])
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    expected_sig = hmac.new(_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided_sig, expected_sig)


def verify_password(password: str) -> bool:
    settings = get_settings()
    if not settings.auth_enabled:
        return True
    return hmac.compare_digest(password.encode("utf-8"), settings.app_access_password.encode("utf-8"))


def extract_token_from_request(request: Request) -> str | None:
    cookie_token = request.cookies.get(COOKIE_NAME)
    if cookie_token:
        return cookie_token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    header_token = request.headers.get("X-Access-Token")
    if header_token:
        return header_token.strip()
    return None


def verify_ws_request(websocket: WebSocket) -> bool:
    settings = get_settings()
    if not settings.auth_enabled:
        return True
    token = (
        websocket.cookies.get(COOKIE_NAME)
        or websocket.query_params.get("token")
        or websocket.headers.get("X-Access-Token")
    )
    if not token:
        auth_header = websocket.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    return verify_access_token(token)


class AccessGateMiddleware(BaseHTTPMiddleware):
    """Protects /api/* endpoints when APP_ACCESS_PASSWORD is configured."""

    async def dispatch(self, request: Request, call_next):
        settings = get_settings()
        path = request.url.path

        if (
            not settings.auth_enabled
            or request.method == "OPTIONS"
            or not path.startswith("/api/")
            or any(path.startswith(prefix) for prefix in PUBLIC_PATH_PREFIXES)
        ):
            return await call_next(request)

        token = extract_token_from_request(request)
        if not verify_access_token(token):
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "访问受限，请输入访问密码登录",
                    "auth_required": True,
                },
            )
        return await call_next(request)
