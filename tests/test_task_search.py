from datetime import datetime, timedelta

from app.database import AsyncSessionLocal
from app.models import Task
from tests.conftest import make_user


async def _tasks(user_id: str, *requests: str):
    start = datetime(2026, 12, 1, 12)
    async with AsyncSessionLocal() as db:
        for i, text in enumerate(requests):
            db.add(Task(user_id=user_id, user_request=text, status="completed", created_at=start + timedelta(hours=i)))
        await db.commit()


async def test_search_matches_request_words(client):
    user, headers = await make_user(client)
    await _tasks(user["id"], "Book me a haircut", "Table for 4 Friday", "HAIRCUT again next month", "100% juice bar")

    found = (await client.get("/tasks", params={"q": "haircut"}, headers=headers)).json()
    assert [t["request"] for t in found] == ["HAIRCUT again next month", "Book me a haircut"]
    # % and _ are taken literally, not as wildcards.
    assert [t["request"] for t in (await client.get("/tasks", params={"q": "100%"}, headers=headers)).json()] \
        == ["100% juice bar"]
    assert (await client.get("/tasks", params={"q": "%"}, headers=headers)).json()[0]["request"] == "100% juice bar"
    assert (await client.get("/tasks", params={"q": "_"}, headers=headers)).json() == []
    assert len((await client.get("/tasks", params={"q": "  "}, headers=headers)).json()) == 4


async def test_search_only_sees_your_tasks(client):
    ada, _ = await make_user(client)
    _, grace_headers = await make_user(client, email="grace@example.com")
    await _tasks(ada["id"], "Book me a haircut")
    assert (await client.get("/tasks", params={"q": "haircut"}, headers=grace_headers)).json() == []


async def test_paging_with_before(client):
    user, headers = await make_user(client)
    await _tasks(user["id"], *[f"task {i}" for i in range(5)])

    first = (await client.get("/tasks", params={"limit": 2}, headers=headers)).json()
    assert [t["request"] for t in first] == ["task 4", "task 3"]
    older = (await client.get("/tasks", params={"limit": 2, "before": first[-1]["created_at"]}, headers=headers)).json()
    assert [t["request"] for t in older] == ["task 2", "task 1"]
    last = (await client.get("/tasks", params={"limit": 2, "before": older[-1]["created_at"]}, headers=headers)).json()
    assert [t["request"] for t in last] == ["task 0"]


async def test_bad_query_values_are_rejected(client):
    _, headers = await make_user(client)
    assert (await client.get("/tasks", params={"q": "x" * 101}, headers=headers)).status_code == 422
    assert (await client.get("/tasks", params={"before": "yesterday"}, headers=headers)).status_code == 422
