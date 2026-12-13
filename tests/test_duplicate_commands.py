import asyncio
import uuid

from app.api import routes
from app.database import AsyncSessionLocal
from app.models import Task
from tests.conftest import make_user


def _no_run(monkeypatch):
    async def no_run(task_id):
        return None
    monkeypatch.setattr(routes, "run_task", no_run)


async def test_double_submit_returns_the_same_task(client, monkeypatch):
    _no_run(monkeypatch)
    _, headers = await make_user(client)
    first = (await client.post("/command", json={"user_input": "Book a haircut tomorrow"}, headers=headers)).json()
    again = (await client.post("/command", json={"user_input": "book a  haircut tomorrow "}, headers=headers)).json()
    assert again["task_id"] == first["task_id"] and again["duplicate"] is True
    assert len((await client.get("/tasks", headers=headers)).json()) == 1


async def test_simultaneous_submits_make_one_task(client, monkeypatch):
    _no_run(monkeypatch)
    _, headers = await make_user(client)
    results = await asyncio.gather(*[
        client.post("/command", json={"user_input": "Table for 4 Friday"}, headers=headers) for _ in range(3)])
    assert len({r.json()["task_id"] for r in results}) == 1
    assert len((await client.get("/tasks", headers=headers)).json()) == 1


async def test_different_requests_and_people_are_not_duplicates(client, monkeypatch):
    _no_run(monkeypatch)
    _, ada = await make_user(client)
    _, grace = await make_user(client, email="grace@example.com")
    a = (await client.post("/command", json={"user_input": "Book a haircut"}, headers=ada)).json()
    b = (await client.post("/command", json={"user_input": "Book a dentist"}, headers=ada)).json()
    c = (await client.post("/command", json={"user_input": "Book a haircut"}, headers=grace)).json()
    assert len({a["task_id"], b["task_id"], c["task_id"]}) == 3


async def test_retrying_a_failed_request_makes_a_new_task(client, monkeypatch):
    _no_run(monkeypatch)
    _, headers = await make_user(client)
    first = (await client.post("/command", json={"user_input": "Book a haircut"}, headers=headers)).json()
    async with AsyncSessionLocal() as db:
        task = await db.get(Task, uuid.UUID(first["task_id"]))
        task.status = "failed"
        await db.commit()
    retry = (await client.post("/command", json={"user_input": "Book a haircut"}, headers=headers)).json()
    assert retry["task_id"] != first["task_id"] and "duplicate" not in retry
