import uuid

import httpx
import respx
from sqlalchemy import func, select

from app.database import AsyncSessionLocal
from app.models import Booking, Task, TaskStep, User, UserMemory
from app.services import account, voice_calls
from tests.conftest import make_user


async def _seed(user_id: str, client, headers):
    await client.post("/memory", json={"key": "phone", "value": "+14165550100"}, headers=headers)
    await client.post("/screening/rules", json={"phone": "416-555-0199", "action": "block"}, headers=headers)
    async with AsyncSessionLocal() as db:
        task = Task(user_id=user_id, user_request="Book a haircut", status="completed")
        task.steps.append(TaskStep(position=0, step_name="search_places", status="done"))
        db.add(task)
        db.add(Booking(user_id=user_id, business_name="Fade Bros", date="2026-12-20", time="3pm"))
        await db.commit()
    await voice_calls.create_call(user_id=user_id, business_name="Fade Bros", transcript=[
        {"role": "jarvis", "content": "Hi, I'd like to book a haircut", "at": "2026-12-13T00:00:00Z"},
    ])


async def _count(model, user_id=None):
    async with AsyncSessionLocal() as db:
        query = select(func.count()).select_from(model)
        if user_id is not None:
            query = query.where(model.user_id == user_id)
        return (await db.execute(query)).scalar_one()


async def test_export_has_everything(client):
    user, headers = await make_user(client)
    await _seed(user["id"], client, headers)

    res = await client.get("/auth/me/export", headers=headers)
    assert res.status_code == 200
    assert "attachment" in res.headers["content-disposition"]
    data = res.json()
    assert data["account"]["email"] == "ada@example.com"
    assert data["memory"]["phone"] == "+14165550100"
    assert data["tasks"][0]["request"] == "Book a haircut"
    assert len(data["tasks"][0]["steps"]) == 1
    assert data["bookings"][0]["business"] == "Fade Bros"
    assert data["screening_rules"][0]["action"] == "block"
    assert data["calls"][0]["transcript"][0]["content"].startswith("Hi")
    assert "user_id" not in data["calls"][0]


async def test_export_only_includes_your_data(client):
    ada, ada_headers = await make_user(client)
    await _seed(ada["id"], client, ada_headers)
    _, grace_headers = await make_user(client, email="grace@example.com")
    data = (await client.get("/auth/me/export", headers=grace_headers)).json()
    assert data["tasks"] == data["bookings"] == data["calls"] == []
    assert data["memory"] == {}


async def test_delete_needs_the_email_typed(client):
    _, headers = await make_user(client)
    res = await client.request("DELETE", "/auth/me", json={"confirm_email": "wrong@example.com"}, headers=headers)
    assert res.status_code == 400
    assert (await client.get("/auth/me", headers=headers)).status_code == 200


async def test_delete_removes_account_and_data_but_not_other_users(client):
    ada, ada_headers = await make_user(client)
    grace, grace_headers = await make_user(client, email="grace@example.com")
    await _seed(ada["id"], client, ada_headers)
    await _seed(grace["id"], client, grace_headers)

    res = await client.request("DELETE", "/auth/me", json={"confirm_email": " ADA@example.com "}, headers=ada_headers)
    assert res.status_code == 200
    assert res.json()["deleted"] == {"calls": 1, "tasks": 1, "bookings": 1, "memory": 1, "screening_rules": 1}

    assert (await client.get("/auth/me", headers=ada_headers)).status_code == 401
    # The old token is dead everywhere, not just on /auth/me.
    for path in ("/tasks", "/memory", "/bookings", "/voice/calls"):
        assert (await client.get(path, headers=ada_headers)).status_code == 401, path
    assert (await client.post("/command", json={"user_input": "hi"}, headers=ada_headers)).status_code == 401
    assert (await client.post("/auth/login", json={"email": "ada@example.com", "password": "correct-horse"})).status_code == 401
    for model in (Task, Booking, UserMemory):
        assert await _count(model, ada["id"]) == 0
        assert await _count(model, grace["id"]) == 1
    assert await _count(TaskStep) == 1  # only Grace's
    assert await voice_calls.list_calls(ada["id"]) == []
    assert len(await voice_calls.list_calls(grace["id"])) == 1

    # The email is free to register again.
    await make_user(client)


@respx.mock
async def test_delete_revokes_google_access(client):
    user, headers = await make_user(client)
    async with AsyncSessionLocal() as db:
        row = await db.get(User, uuid.UUID(user["id"]))
        row.google_refresh_token = "refresh-123"
        await db.commit()
    revoke = respx.post(account.GOOGLE_REVOKE_URL).mock(return_value=httpx.Response(200))

    res = await client.request("DELETE", "/auth/me", json={"confirm_email": "ada@example.com"}, headers=headers)
    assert res.status_code == 200
    assert revoke.called
    assert b"refresh-123" in revoke.calls[0].request.content


@respx.mock
async def test_delete_still_works_when_google_is_down(client):
    user, headers = await make_user(client)
    async with AsyncSessionLocal() as db:
        row = await db.get(User, uuid.UUID(user["id"]))
        row.google_refresh_token = "refresh-123"
        await db.commit()
    respx.post(account.GOOGLE_REVOKE_URL).mock(side_effect=httpx.ConnectError("down"))

    res = await client.request("DELETE", "/auth/me", json={"confirm_email": "ada@example.com"}, headers=headers)
    assert res.status_code == 200
