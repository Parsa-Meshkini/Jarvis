import html
import json
import logging
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.memory import get_all_preferences, save_preference
from app.core import ratelimit
from app.core.config import settings
from app.database import get_db
from app.models import User
from app.services import account
from app.services.auth_service import (
    LEGACY_GOOGLE_PASSWORD,
    create_token,
    create_user,
    decode_token,
    get_current_user,
    get_user_by_email,
    verify_password,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USER_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GOOGLE_SCOPES = "openid email profile https://www.googleapis.com/auth/calendar"
STATE_COOKIE = "jarvis_oauth_state"


def _valid_email(value: str) -> str:
    value = value.strip().lower()
    local, _, domain = value.partition("@")
    if not local or "." not in domain or " " in value or len(value) > 255:
        raise ValueError("Enter a valid email address")
    return value


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str
    password: str = Field(min_length=8, max_length=128)

    _email = field_validator("email")(_valid_email)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Name cannot be blank")
        return value.strip()


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=128)


def _session(user: User) -> dict:
    return {"token": create_token(str(user.id), user.email), "user": user.public()}


@router.post("/register")
async def register(body: RegisterRequest, request: Request, db: AsyncSession = Depends(get_db)):
    await ratelimit.enforce(
        "register", ratelimit.client_ip(request),
        settings.REGISTER_RATE_LIMIT, settings.REGISTER_RATE_WINDOW,
        "Too many sign-ups from this network, try again later",
    )
    if await get_user_by_email(body.email, db):
        raise HTTPException(status_code=409, detail="That email is already registered")
    user = await create_user(body.name, body.email, body.password, db)
    return _session(user)


@router.post("/login")
async def login(body: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    email = body.email.strip().lower()
    attempt = f"{ratelimit.client_ip(request)}:{email}"
    too_many = "Too many sign-in attempts, try again in a few minutes"
    await ratelimit.enforce("login", attempt, settings.LOGIN_RATE_LIMIT, settings.LOGIN_RATE_WINDOW, too_many)
    await ratelimit.enforce(
        "login-account", email, settings.LOGIN_ACCOUNT_RATE_LIMIT, settings.LOGIN_RATE_WINDOW, too_many,
    )
    user = await get_user_by_email(body.email, db)
    if user and body.password == LEGACY_GOOGLE_PASSWORD and verify_password(body.password, user.password):
        # Close the old Google-placeholder password for good.
        user.password = None
        await db.commit()
        user = None
    if not user or not verify_password(body.password, user.password):
        if user and user.password is None:
            raise HTTPException(status_code=401, detail="This account uses Google sign-in")
        raise HTTPException(status_code=401, detail="Invalid email or password")
    await ratelimit.clear("login", attempt)
    await ratelimit.clear("login-account", email)
    return _session(user)


async def _account(claims: dict, db: AsyncSession) -> User:
    user = await account.get_user(claims, db)
    if not user:
        raise HTTPException(status_code=401, detail="Account no longer exists")
    return user


@router.get("/me")
async def me(claims: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return (await _account(claims, db)).public()


@router.get("/me/export")
async def export_me(claims: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Everything Jarvis keeps about you, as one JSON download."""
    data = await account.export_data(await _account(claims, db), db)
    return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="jarvis-data.json"'})


class DeleteAccountRequest(BaseModel):
    confirm_email: str


@router.delete("/me")
async def delete_me(
    body: DeleteAccountRequest,
    claims: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user = await _account(claims, db)
    if body.confirm_email.strip().lower() != user.email.lower():
        raise HTTPException(status_code=400, detail="Type your account email to confirm")
    return {"deleted": await account.delete_account(user, db)}


# ── Google OAuth ──────────────────────────────────────────────────────────────

def _origin(url: str) -> str:
    parts = urlparse(url)
    return f"{parts.scheme}://{parts.netloc}"


def _html_redirect(url: str) -> HTMLResponse:
    """Client-side redirect. Avoids browsers refusing an HTTPS (ngrok) → HTTP (localhost) 30x."""
    return HTMLResponse(
        f"<!doctype html><meta charset='utf-8'><title>Redirecting…</title>"
        f"<script>window.location.replace({json.dumps(url)})</script>"
        f"<a href='{html.escape(url, quote=True)}'>Continue</a>",
        headers={"Cache-Control": "no-store"},
    )


def _frontend(path: str, **fragment: str) -> HTMLResponse:
    url = f"{settings.FRONTEND_URL.rstrip('/')}{path}"
    return _html_redirect(f"{url}#{urlencode(fragment)}" if fragment else url)


@router.get("/google")
async def google_login(request: Request):
    if not settings.google_oauth_configured:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured")

    # The state cookie must be set on the host Google will redirect back to.
    callback_origin = _origin(settings.GOOGLE_REDIRECT_URI)
    if _origin(str(request.url)) != callback_origin:
        return RedirectResponse(f"{callback_origin}/auth/google", status_code=303)

    nonce = secrets.token_urlsafe(24)
    state = create_token(nonce, "", purpose="oauth_state", expires=timedelta(minutes=10))
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": GOOGLE_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    response = RedirectResponse(f"{GOOGLE_AUTH_URL}?{urlencode(params)}", status_code=303)
    response.set_cookie(
        STATE_COOKIE, nonce, max_age=600, httponly=True, samesite="lax",
        secure=settings.GOOGLE_REDIRECT_URI.startswith("https"),
    )
    return response


@router.get("/google/callback")
async def google_callback(request: Request, db: AsyncSession = Depends(get_db)):
    qp = request.query_params
    if qp.get("error"):
        return _frontend("/login", error=qp["error"])

    claims = decode_token(qp.get("state", ""), purpose="oauth_state")
    if not claims or claims.get("sub") != request.cookies.get(STATE_COOKIE):
        logger.warning("Google OAuth state mismatch")
        return _frontend("/login", error="state_mismatch")
    if not qp.get("code"):
        return _frontend("/login", error="no_code")

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            token_res = await client.post(GOOGLE_TOKEN_URL, data={
                "code": qp["code"],
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": settings.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            })
            tokens = token_res.json()
            if "access_token" not in tokens:
                logger.error("Google token exchange failed: %s", tokens.get("error"))
                return _frontend("/login", error="token_failed")
            profile = (await client.get(
                GOOGLE_USER_URL, headers={"Authorization": f"Bearer {tokens['access_token']}"}
            )).json()
    except httpx.HTTPError as exc:
        logger.error("Google OAuth request failed: %s", exc)
        return _frontend("/login", error="google_unreachable")

    email = profile.get("email")
    # Signing in by email can link to an existing Jarvis account, so Google must have
    # confirmed the address; a missing flag counts as unverified.
    if not email or profile.get("verified_email") is not True:
        return _frontend("/login", error="no_email")

    user = await get_user_by_email(email, db)
    is_new = user is None
    if is_new:
        user = await create_user(profile.get("name") or email.split("@")[0], email, None, db)
    if tokens.get("refresh_token"):
        user.google_refresh_token = tokens["refresh_token"]
    await db.commit()

    user_id = str(user.id)
    if "name" not in await get_all_preferences(user_id) and profile.get("given_name"):
        await save_preference(user_id, "name", profile["given_name"])

    response = _frontend("/auth/callback", token=create_token(user_id, user.email), new="1" if is_new else "0")
    response.delete_cookie(STATE_COOKIE)
    return response
