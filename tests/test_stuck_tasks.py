from datetime import timedelta

from app.database import AsyncSessionLocal
from app.models import Task, TaskStep
from app.models.models import utcnow
from app.services import task_runner
from app.workers import agent_worker
from tests.conftest import make_user


async def _task(status: str, minutes_ago: int, request="Book a haircut") -> str:
    at = utcnow() - timedelta(minutes=minutes_ago)
    async with AsyncSessionLocal() as db:
        task = Task(user_id="u1", user_request=request, status=status, created_at=at, updated_at=at)
        task.steps.append(TaskStep(position=0, step_name="search_places", status="completed"))
        task.steps.append(TaskStep(position=1, step_name="call_business", status="pending"))
        db.add(task)
        await db.commit()
        return str(task.id)


async def _get(task_id: str) -> Task:
    async with AsyncSessionLocal() as db:
        return await task_runner._load(db, task_id)


async def test_tasks_stuck_mid_run_are_failed():
    stuck = [await _task(s, 20) for s in ("queued", "planning", "executing")]
    recent = await _task("executing", 2)
    done = await _task("completed", 60)
    waiting = await _task("awaiting_approval", 60)

    assert await task_runner.fail_stale_tasks() == 3
    for task_id in stuck:
        task = await _get(task_id)
        assert task.status == "failed" and "Try again" in task.error
        assert [s.status for s in task.steps] == ["completed", "skipped"]
    assert (await _get(recent)).status == "executing"
    assert (await _get(done)).status == "completed"
    assert (await _get(waiting)).status == "awaiting_approval"
    # Running again finds nothing new.
    assert await task_runner.fail_stale_tasks() == 0


async def test_worker_runs_the_check():
    await _task("executing", 30)
    assert await agent_worker.stuck_tasks({}) == 1
    assert any(job.coroutine is agent_worker.stuck_tasks for job in agent_worker.WorkerSettings.cron_jobs)


async def test_failed_stuck_task_shows_its_error(client):
    user, headers = await make_user(client)
    at = utcnow() - timedelta(minutes=30)
    async with AsyncSessionLocal() as db:
        task = Task(user_id=user["id"], user_request="Book a haircut", status="planning", created_at=at, updated_at=at)
        db.add(task)
        await db.commit()
        task_id = str(task.id)
    await task_runner.fail_stale_tasks()
    body = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert body["status"] == "failed" and "restarted" in body["error"]
