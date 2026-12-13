"""Plans, executes and persists tasks. Used by the ARQ worker and the in-process fallback."""
import json
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.agents.executor import execute_plan, overall_status, summarize
from app.agents.planner import plan_task
from app.database import AsyncSessionLocal
from app.core.config import settings
from app.models import Task, TaskStatus, TaskStep
from app.models.models import utcnow
from app.services.llm_service import LLMError
from app.tools.timeparse import now

logger = logging.getLogger(__name__)


async def _load(db, task_id: str) -> Task | None:
    try:
        key = uuid.UUID(str(task_id))
    except ValueError:
        return None
    result = await db.execute(select(Task).options(selectinload(Task.steps)).where(Task.id == key))
    return result.scalar_one_or_none()


IN_FLIGHT = (TaskStatus.QUEUED.value, TaskStatus.PLANNING.value, TaskStatus.EXECUTING.value)
STALE_MESSAGE = "Jarvis stopped while working on this (it was probably restarted). Try again."


async def fail_stale_tasks() -> int:
    """Mark tasks stuck mid-run (the process running them died) as failed, so the user can retry.

    Planning and running a plan take seconds; calls run separately and don't keep a
    task in these states, so anything untouched for STALE_TASK_MINUTES is stuck.
    """
    cutoff = utcnow() - timedelta(minutes=max(settings.STALE_TASK_MINUTES, 1))
    async with AsyncSessionLocal() as db:
        stale = (await db.execute(
            select(Task).options(selectinload(Task.steps))
            .where(Task.status.in_(IN_FLIGHT), Task.updated_at < cutoff)
        )).scalars().all()
        for task in stale:
            task.status, task.error = TaskStatus.FAILED.value, STALE_MESSAGE
            for step in task.steps:
                if step.status == "pending":
                    step.status = "skipped"
        await db.commit()
    if stale:
        logger.warning("Marked %d stuck task(s) as failed", len(stale))
    return len(stale)


def _rows_as_results(task: Task) -> list[dict]:
    return [{"tool": s.step_name, "status": s.status, "output": json.loads(s.output) if s.output else {}}
            for s in task.steps]


def _refresh_outcome(task: Task) -> None:
    results = _rows_as_results(task)
    task.status = overall_status([r["status"] for r in results if r["status"] != "pending"])
    task.summary = summarize(results)


async def _execute(db, task: Task, start_at: int = 0, approved: bool = False) -> str:
    rows = {s.position: s for s in task.steps}

    async def on_step(result: dict) -> None:
        row = rows[result["position"]]
        row.step_name = result["tool"]
        row.status = result["status"]
        row.output = json.dumps(result["output"], default=str)
        await db.commit()

    task.status = TaskStatus.EXECUTING.value
    await db.commit()
    execution = await execute_plan(task.plan, user_id=task.user_id, task_id=str(task.id), on_step=on_step,
                                   start_at=start_at, facts=(task.plan or {}).get("facts"), approved=approved)
    if execution["paused_at"] is not None:
        # Remember where to pick up, and what the earlier steps found.
        paused = next(r for r in execution["results"] if r["position"] == execution["paused_at"])
        task.plan = {**task.plan, "facts": execution["facts"], "resume_at": execution["paused_at"],
                     "scheduled_for": paused["output"].get("scheduled_for")}
    _refresh_outcome(task)
    await db.commit()
    return task.status


async def run_task(task_id: str) -> str:
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        if task is None:
            logger.error("Task %s not found", task_id)
            return "not_found"
        try:
            if not task.plan:  # tasks from the Upcoming view or repeat bookings arrive pre-planned
                task.status = TaskStatus.PLANNING.value
                await db.commit()
                try:
                    task.plan = await plan_task(task.user_request, task.user_id)
                except LLMError as exc:
                    task.status, task.error = TaskStatus.FAILED.value, str(exc)
                    await db.commit()
                    return task.status

            task.goal = (task.plan.get("goal") or "")[:255]
            if not task.plan.get("steps"):
                task.status = TaskStatus.FAILED.value
                task.error = f"Jarvis can't do that yet, {task.plan.get('goal')}"
                await db.commit()
                return task.status

            task.steps = [TaskStep(position=i, step_name=s["tool"], reason=s.get("reason", ""), status="pending")
                          for i, s in enumerate(task.plan["steps"])]
            await db.commit()
            status = await _execute(db, task)
            logger.info("Task %s: %s", task_id, status)
            return status
        except Exception as exc:
            logger.exception("Task %s crashed", task_id)
            await db.rollback()
            return await _fail(task_id, f"Unexpected error: {exc}")


async def _fail(task_id: str, message: str) -> str:
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        if task:
            task.status, task.error = TaskStatus.FAILED.value, message
            await db.commit()
    return TaskStatus.FAILED.value


def change_call_time(task: Task, date: str | None, time: str | None) -> bool:
    """Use the day/time the user picked on the approval card. False if this call can't be changed."""
    resume_at = (task.plan or {}).get("resume_at", 0)
    step = next((s for s in task.steps if s.position == resume_at), None)
    output = json.loads(step.output) if step and step.output else {}
    facts = dict((task.plan or {}).get("facts") or {})
    if not output.get("editable") or "legs" in facts:
        return False
    # Facts from earlier steps win over the planner's params, so the change goes there.
    if date:
        facts["date"] = date
    if time:
        facts["time"] = time
    # The calendar was checked for the old day/time; check again once it's booked.
    facts["time_changed"] = True
    task.plan = {**task.plan, "facts": facts}
    return True


async def approve_task(task_id: str, date: str | None = None, time: str | None = None) -> str:
    """Place the call the task was waiting on (at the day/time the user chose, if any), then run the rest."""
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        if task is None or task.status != TaskStatus.AWAITING_APPROVAL.value:
            return "not_waiting"
        if (date or time) and change_call_time(task, date, time):
            await db.commit()
        try:
            return await _execute(db, task, start_at=task.plan.get("resume_at", 0), approved=True)
        except Exception as exc:
            logger.exception("Resuming task %s crashed", task_id)
            await db.rollback()
            return await _fail(task_id, f"Unexpected error: {exc}")


async def run_scheduled_calls() -> list[str]:
    """Place approved calls that were waiting for calling hours, once their time has come."""
    current = now()
    async with AsyncSessionLocal() as db:
        waiting = (await db.execute(
            select(Task.id, Task.plan).where(Task.status == TaskStatus.SCHEDULED.value)
        )).all()
    due = []
    for task_id, plan in waiting:
        try:
            when = datetime.fromisoformat((plan or {}).get("scheduled_for") or "")
        except ValueError:
            when = current  # no time saved: don't leave it waiting forever
        if when <= current:
            due.append(str(task_id))
    for task_id in due:
        async with AsyncSessionLocal() as db:
            task = await _load(db, task_id)
            if task is None or task.status != TaskStatus.SCHEDULED.value:
                continue  # cancelled meanwhile
            try:
                await _execute(db, task, start_at=task.plan.get("resume_at", 0), approved=True)
            except Exception as exc:
                logger.exception("Running scheduled task %s crashed", task_id)
                await db.rollback()
                await _fail(task_id, f"Unexpected error: {exc}")
    if due:
        logger.info("Placed %d scheduled call(s)", len(due))
    return due


async def decline_task(task_id: str) -> str:
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        if task is None or task.status not in (TaskStatus.AWAITING_APPROVAL.value, TaskStatus.SCHEDULED.value):
            return "not_waiting"
        for step in task.steps:
            if step.status in ("awaiting_approval", "scheduled"):
                step.status = "skipped"
                step.output = json.dumps({"status": "skipped", "message": "You chose not to make this call"})
            elif step.status == "pending":
                step.status = "skipped"
                step.output = json.dumps({"status": "skipped", "message": "Skipped"})
        _refresh_outcome(task)
        await db.commit()
        return task.status


async def note_call_progress(task_id: str | None, step_position: int | None, **output) -> None:
    """Update the step that placed a call while it is still going (e.g. trying another place)."""
    if not task_id or step_position is None:
        return
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        step = next((s for s in task.steps if s.position == step_position), None) if task else None
        if step is None:
            return
        step.output = json.dumps({**json.loads(step.output or "{}"), **output}, default=str)
        _refresh_outcome(task)
        await db.commit()


async def finish_call(task_id: str | None, step_position: int | None = None, *, outcome: dict,
                      calendar_output: dict | None = None) -> None:
    """Record how a call ended on the task that started it.

    `outcome` replaces the call step's output (status, message, booked_time/answer…).
    A deferred add_to_calendar step is resolved with `calendar_output`, or skipped. In a day plan
    only the calendar step for the same stop as the call is resolved.
    """
    if not task_id:
        return
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        if task is None:
            return
        call_step = next((s for s in task.steps if s.position == step_position), None)
        stop = json.loads(call_step.output or "{}").get("stop") if call_step else None
        for step in task.steps:
            if step.position == step_position:
                step.output = json.dumps({**json.loads(step.output or "{}"), **outcome}, default=str)
                step.status = "failed" if outcome.get("status") in ("not_booked", "error", "failed", "stopped") else "completed"
            elif (step.step_name == "add_to_calendar" and step.status == "deferred"
                  and json.loads(step.output or "{}").get("stop") == stop):
                tag = {"stop": stop} if stop else {}
                if calendar_output is None:
                    step.status = "skipped"
                    step.output = json.dumps({"status": "skipped", "message": "Nothing was booked, so nothing to add",
                                              **tag})
                else:
                    step.status = "failed" if calendar_output.get("status") == "error" else "completed"
                    step.output = json.dumps({**calendar_output, **tag}, default=str)
        _refresh_outcome(task)
        await db.commit()
