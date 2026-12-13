from urllib.parse import parse_qs, urlparse

import httpx
import respx

from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import User
from app.services.auth_service import create_token, hash_password
from tests.conftest import make_user


async def test_register_login_and_me(client):
    user, headers = await make_user(client, email="Ada@Example.com")
    assert user["email"] == "ada@example.com"
    assert user["google_connected"] is False

    res = await client.post("/auth/login", json={"email": "ADA@example.com", "password": "correct-horse"})
    assert res.status_code == 200
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {res.json()['token']}"})
    assert me.json()["id"] == user["id"]


async def test_register_rejects_duplicates_and_bad_input(client):
    await make_user(client)
    assert (await client.post("/auth/register", json={
        "name": "Ada", "email": "ada@example.com", "password": "another-pass"})).status_code == 409
    assert (await client.post("/auth/register", json={
        "name": "Ada", "email": "not-an-email", "password": "long-enough"})).status_code == 422
    assert (await client.post("/auth/register", json={
        "name": "Ada", "email": "b@example.com", "password": "short"})).status_code == 422
    assert (await client.post("/auth/register", json={
        "name": "   ", "email": "c@example.com", "password": "long-enough"})).status_code == 422


async def test_wrong_password_and_bad_tokens(client):
    await make_user(client)
    res = await client.post("/auth/login", json={"email": "ada@example.com", "password": "wrong-password"})
    assert res.status_code == 401
    assert (await client.get("/auth/me")).status_code == 401
    assert (await client.get("/auth/me", headers={"Authorization": "Bearer nonsense"})).status_code == 401
    # A token of another purpose (OAuth state) is not a session.
    state = create_token("nonce", "", purpose="oauth_state")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {state}"})).status_code == 401


async def test_legacy_google_placeholder_password_cannot_sign_in(client):
    async with AsyncSessionLocal() as db:
        db.add(User(name="Old", email="old@example.com", password=hash_password("google-oauth")))
        await db.commit()

    res = await client.post("/auth/login", json={"email": "old@example.com", "password": "google-oauth"})
    assert res.status_code == 401
    # The placeholder is now gone for good.
    res = await client.post("/auth/login", json={"email": "old@example.com", "password": "google-oauth"})
    assert res.json()["detail"] == "This account uses Google sign-in"


async def test_google_sign_in_unconfigured(client):
    assert (await client.get("/auth/google")).status_code == 503


async def test_google_oauth_flow(client, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "client-secret")
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", "http://testserver/auth/google/callback")

    start = await client.get("/auth/google")
    assert start.status_code == 303
    params = parse_qs(urlparse(start.headers["location"]).query)
    assert params["redirect_uri"] == ["http://testserver/auth/google/callback"]
    state = params["state"][0]

    # A forged callback without the browser's state cookie is refused.
    client.cookies.clear()
    forged = await client.get("/auth/google/callback", params={"code": "abc", "state": state})
    assert "state_mismatch" in forged.text

    start = await client.get("/auth/google")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    with respx.mock:
        respx.post("https://oauth2.googleapis.com/token").mock(return_value=httpx.Response(
            200, json={"access_token": "at", "refresh_token": "rt-123"}))
        respx.get("https://www.googleapis.com/oauth2/v2/userinfo").mock(return_value=httpx.Response(
            200, json={"email": "Grace@Example.com", "name": "Grace Hopper", "given_name": "Grace",
                       "verified_email": True}))
        done = await client.get("/auth/google/callback", params={"code": "abc", "state": state})

    assert done.status_code == 200
    assert "http://localhost:3000/auth/callback#token=" in done.text
    assert "new=1" in done.text

    async with AsyncSessionLocal() as db:
        from sqlalchemy import select
        user = (await db.execute(select(User).where(User.email == "grace@example.com"))).scalar_one()
        assert user.google_refresh_token == "rt-123"
        assert user.password is None

    # Google-only accounts have no password to guess.
    res = await client.post("/auth/login", json={"email": "grace@example.com", "password": "google-oauth"})
    assert res.status_code == 401


async def test_google_login_bounces_to_callback_host(client, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "client-secret")
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", "https://abc.ngrok-free.app/auth/google/callback")
    res = await client.get("/auth/google")
    assert res.status_code == 303
    assert res.headers["location"] == "https://abc.ngrok-free.app/auth/google"


async def _google_callback(client, monkeypatch, token_response, profile=None, **params):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "client-secret")
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", "http://testserver/auth/google/callback")
    start = await client.get("/auth/google")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    with respx.mock:
        if isinstance(token_response, Exception):
            respx.post("https://oauth2.googleapis.com/token").mock(side_effect=token_response)
        else:
            respx.post("https://oauth2.googleapis.com/token").mock(return_value=token_response)
        respx.get("https://www.googleapis.com/oauth2/v2/userinfo").mock(
            return_value=httpx.Response(200, json=profile or {}))
        return await client.get("/auth/google/callback", params={"code": "abc", "state": state, **params})


async def test_unverified_or_unconfirmed_google_emails_cannot_sign_in(client, monkeypatch):
    # Someone who already has a password account with this email.
    await make_user(client, email="ada@example.com")
    tokens = httpx.Response(200, json={"access_token": "at"})
    for profile in ({"email": "ada@example.com", "verified_email": False},
                    {"email": "ada@example.com"},  # flag missing: not proof of ownership
                    {"verified_email": True}):
        res = await _google_callback(client, monkeypatch, tokens, profile)
        assert "error=no_email" in res.text and "token=" not in res.text


async def test_verified_google_email_signs_in_to_the_existing_account(client, monkeypatch):
    user, _ = await make_user(client, email="ada@example.com")
    res = await _google_callback(client, monkeypatch, httpx.Response(200, json={"access_token": "at"}),
                                 {"email": "ada@example.com", "verified_email": True})
    assert "/auth/callback#token=" in res.text and "new=0" in res.text


async def test_google_callback_errors(client, monkeypatch):
    # The user said no on Google's screen.
    res = await client.get("/auth/google/callback", params={"error": "access_denied"})
    assert "error=access_denied" in res.text
    # Google wouldn't swap the code for a token.
    res = await _google_callback(client, monkeypatch, httpx.Response(400, json={"error": "invalid_grant"}))
    assert "error=token_failed" in res.text
    # Google unreachable.
    res = await _google_callback(client, monkeypatch, httpx.ConnectError("down"))
    assert "error=google_unreachable" in res.text


async def test_google_callback_without_a_code(client, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "client-secret")
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", "http://testserver/auth/google/callback")
    start = await client.get("/auth/google")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    assert "error=no_code" in (await client.get("/auth/google/callback", params={"state": state})).text
