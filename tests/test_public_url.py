"""Finding the public URL Twilio can reach: explicit settings, else the local ngrok agent."""
import httpx
import pytest
import respx

import app.core.public_url as public_url
from app.core.config import settings


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(public_url, "_discovered", "")
    monkeypatch.setattr(settings, "PUBLIC_URL", "")
    monkeypatch.setattr(settings, "NGROK_URL", "")
    monkeypatch.setattr(settings, "NGROK_API_URLS", "http://ngrok:4040, http://localhost:4040")


async def test_explicit_settings_win(monkeypatch):
    monkeypatch.setattr(settings, "NGROK_URL", "https://from-ngrok-url.example/")
    assert await public_url.get_public_url() == "https://from-ngrok-url.example"
    monkeypatch.setattr(settings, "PUBLIC_URL", "https://jarvis.example.com/")
    assert await public_url.get_public_url() == "https://jarvis.example.com"


@respx.mock
async def test_discovers_the_https_tunnel_and_remembers_it():
    respx.get("http://ngrok:4040/api/tunnels").mock(side_effect=httpx.ConnectError("not in docker"))
    local = respx.get("http://localhost:4040/api/tunnels").mock(return_value=httpx.Response(200, json={"tunnels": [
        {"proto": "http", "public_url": "http://abc.ngrok-free.app"},
        {"proto": "https", "public_url": "https://abc.ngrok-free.app/"},
    ]}))
    assert await public_url.get_public_url() == "https://abc.ngrok-free.app"
    assert await public_url.get_public_url() == "https://abc.ngrok-free.app"
    assert local.call_count == 1  # cached after the first find


@respx.mock
async def test_no_tunnel_means_no_url():
    respx.get("http://ngrok:4040/api/tunnels").mock(return_value=httpx.Response(200, json={"tunnels": []}))
    respx.get("http://localhost:4040/api/tunnels").mock(return_value=httpx.Response(500, text="oops"))
    assert await public_url.get_public_url() == ""
