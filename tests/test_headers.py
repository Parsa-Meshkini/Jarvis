async def test_security_headers_on_every_response(client):
    for path in ("/health", "/does-not-exist"):
        res = await client.get(path)
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["x-frame-options"] == "DENY"
        assert res.headers["referrer-policy"] == "no-referrer"
        assert "strict-transport-security" not in res.headers  # plain http in tests


async def test_hsts_over_https(client):
    res = await client.get("/health", headers={"X-Forwarded-Proto": "https"})
    assert res.headers["strict-transport-security"].startswith("max-age=")


async def test_cors_preflight_still_works(client):
    res = await client.options("/command", headers={
        "Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"})
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "http://localhost:3000"


async def test_integrations_report_webhook_signature_checks(client, monkeypatch):
    from app.core.config import settings
    from tests.conftest import make_user

    _, headers = await make_user(client)
    assert (await client.get("/integrations", headers=headers)).json()["webhook_signatures"] is True
    monkeypatch.setattr(settings, "VALIDATE_TWILIO_SIGNATURE", False)
    assert (await client.get("/integrations", headers=headers)).json()["webhook_signatures"] is False
