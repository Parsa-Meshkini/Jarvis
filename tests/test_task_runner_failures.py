"""What the user sees when a task can't be planned or run."""
import app.agents.planner as planner
from app.database import AsyncSessionLocal
from app.models import Task
from app.services import task_runner
from app.services.llm_service import LLMError
from tests.conftest import make_user


async def _task(user_id: str, plan=None, status="queued") -> str:
    async with AsyncSessionLocal() as db:
        task = Task(user_id=user_id, user_request="Book a haircut", status=status, plan=plan)
        db.add(task)
        await db.commit()
        return str(task.id)


async def _get(client, headers, task_id):
    return (await client.get(f"/tasks/{task_id}", headers=headers)).json()


async def test_unknown_task():
    assert await task_runner.run_task("00000000-0000-0000-0000-000000000000") == "not_found"
    assert await task_runner.run_task("not-a-uuid") == "not_found"


async def test_ai_down_while_planning(client, monkeypatch):
    async def down(system, user, **_):
        raise LLMError("The AI service is rate limited, try again in a moment", rate_limited=True)
    monkeypatch.setattr(planner, "complete_json", down)
    user, headers = await make_user(client)
    task_id = await _task(user["id"])
    assert await task_runner.run_task(task_id) == "failed"
    task = await _get(client, headers, task_id)
    assert task["status"] == "failed" and "rate limited" in task["error"]


async def test_a_plan_with_nothing_to_do(client):
    user, headers = await make_user(client)
    task_id = await _task(user["id"], plan={"goal": "order a pizza for delivery", "steps": []})
    assert await task_runner.run_task(task_id) == "failed"
    task = await _get(client, headers, task_id)
    assert task["error"] == "Jarvis can't do that yet, order a pizza for delivery"


async def test_a_crash_fails_the_task_instead_of_leaving_it_running(client, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("database went away")
    monkeypatch.setattr(task_runner, "execute_plan", boom)
    user, headers = await make_user(client)
    task_id = await _task(user["id"], plan={"goal": "x", "steps": [{"tool": "search_places", "params": {}}]})
    assert await task_runner.run_task(task_id) == "failed"
    task = await _get(client, headers, task_id)
    assert task["status"] == "failed" and task["error"] == "Unexpected error: database went away"


async def test_approving_or_declining_a_task_that_isnt_waiting(client):
    user, _ = await make_user(client)
    task_id = await _task(user["id"], status="completed")
    assert await task_runner.approve_task(task_id) == "not_waiting"
    assert await task_runner.decline_task(task_id) == "not_waiting"
    assert await task_runner.approve_task("00000000-0000-0000-0000-000000000000") == "not_waiting"


async def test_a_crash_while_resuming_fails_the_task(client, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("twilio exploded")
    monkeypatch.setattr(task_runner, "execute_plan", boom)
    user, headers = await make_user(client)
    task_id = await _task(user["id"], status="awaiting_approval",
                          plan={"goal": "x", "steps": [{"tool": "call_business"}], "resume_at": 0})
    assert await task_runner.approve_task(task_id) == "failed"
    assert (await _get(client, headers, task_id))["error"] == "Unexpected error: twilio exploded"


async def test_api_refuses_to_approve_a_finished_task(client):
    user, headers = await make_user(client)
    task_id = await _task(user["id"], status="completed")
    assert (await client.post(f"/tasks/{task_id}/approve", headers=headers)).status_code == 409
    assert (await client.post(f"/tasks/{task_id}/decline", headers=headers)).status_code == 409
