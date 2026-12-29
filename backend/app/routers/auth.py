"""Authentication endpoints for optional APP_ACCESS_PASSWORD gate."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.auth import (
    COOKIE_NAME,
    TOKEN_TTL_SECONDS,
    extract_token_from_request,
    issue_access_token,
    verify_access_token,
    verify_password,
)
from app.config import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    password: str


@router.get("/status")
def auth_status(request: Request) -> dict:
    settings = get_settings()
    if not settings.auth_enabled:
        return {"auth_required": False, "authenticated": True}
    token = extract_token_from_request(request)
    return {
        "auth_required": True,
        "authenticated": verify_access_token(token),
    }


@router.post("/login")
def login(payload: LoginRequest, response: Response) -> dict:
    settings = get_settings()
    if not settings.auth_enabled:
        return {"authenticated": True, "auth_required": False, "token": ""}

    if not verify_password(payload.password):
        raise HTTPException(status_code=401, detail="访问密码错误")

    token = issue_access_token()
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=TOKEN_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"authenticated": True, "auth_required": True, "token": token}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"authenticated": False}
