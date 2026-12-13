from app.api import routes
from app.core.config import settings
from tests.conftest import make_user


async def test_login_is_limited_per_email_and_resets_on_success(client, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", 3)
    await make_user(client)
    wrong = {"email": "ada@example.com", "password": "wrong-password"}

    for _ in range(2):
        assert (await client.post("/auth/login", json=wrong)).status_code == 401
    # A correct login inside the limit works and clears the counter.
    ok = await client.post("/auth/login", json={"email": "ada@example.com", "password": "correct-horse"})
    assert ok.status_code == 200

    for _ in range(3):
        assert (await client.post("/auth/login", json=wrong)).status_code == 401
    blocked = await client.post("/auth/login", json={"email": "ADA@example.com", "password": "correct-horse"})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0

    # Another account from the same network is unaffected.
    await make_user(client, email="grace@example.com")
    other = await client.post("/auth/login", json={"email": "grace@example.com", "password": "correct-horse"})
    assert other.status_code == 200


async def test_register_is_limited_per_ip(client, monkeypatch):
    monkeypatch.setattr(settings, "REGISTER_RATE_LIMIT", 2)
    await make_user(client, email="a@example.com")
    await make_user(client, email="b@example.com")
    res = await client.post("/auth/register", json={"name": "C", "email": "c@example.com", "password": "long-enough"})
    assert res.status_code == 429


async def test_commands_are_limited_per_account(client, monkeypatch):
    monkeypatch.setattr(settings, "COMMAND_RATE_LIMIT", 2)

    async def no_run(task_id):
        return None
    monkeypatch.setattr(routes, "run_task", no_run)

    _, ada = await make_user(client)
    _, grace = await make_user(client, email="grace@example.com")
    for i in range(2):
        assert (await client.post("/command", json={"user_input": f"find coffee {i}"}, headers=ada)).status_code == 202
    blocked = await client.post("/command", json={"user_input": "find tea"}, headers=ada)
    assert blocked.status_code == 429
    assert "few minutes" in blocked.json()["detail"]
    assert (await client.post("/command", json={"user_input": "find coffee"}, headers=grace)).status_code == 202


async def test_zero_turns_a_limit_off(client, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", 0)
    await make_user(client)
    for _ in range(15):
        res = await client.post("/auth/login", json={"email": "ada@example.com", "password": "nope-nope"})
        assert res.status_code == 401


async def test_faked_forwarded_ips_still_hit_the_per_account_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", 3)
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_RATE_LIMIT", 5)
    await make_user(client)
    wrong = {"email": "ada@example.com", "password": "wrong-password"}

    for i in range(5):
        res = await client.post("/auth/login", json=wrong, headers={"X-Forwarded-For": f"203.0.113.{i}"})
        assert res.status_code == 401
    res = await client.post("/auth/login", json=wrong, headers={"X-Forwarded-For": "203.0.113.99"})
    assert res.status_code == 429
