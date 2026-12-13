"""Plans, executes and persists a task. Used by the ARQ worker and the in-process fallback."""
import json
import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.agents.executor import execute_plan
from app.agents.planner import plan_task
from app.database import AsyncSessionLocal
from app.models import Task, TaskStatus, TaskStep
from app.services.llm_service import LLMError

logger = logging.getLogger(__name__)


async def _load(db, task_id: str) -> Task | None:
    result = await db.execute(
        select(Task).options(selectinload(Task.steps)).where(Task.id == uuid.UUID(task_id))
    )
    return result.scalar_one_or_none()


async def run_task(task_id: str) -> str:
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        if task is None:
            logger.error("Task %s not found", task_id)
            return "not_found"

        try:
            task.status = TaskStatus.PLANNING.value
            await db.commit()

            try:
                plan = await plan_task(task.user_request, task.user_id)
            except LLMError as exc:
                task.status, task.error = TaskStatus.FAILED.value, str(exc)
                await db.commit()
                return task.status

            task.plan, task.goal = plan, plan["goal"][:255]
            if not plan["steps"]:
                task.status = TaskStatus.FAILED.value
                task.error = f"Jarvis can't do that yet — {plan['goal']}"
                await db.commit()
                return task.status

            task.status = TaskStatus.EXECUTING.value
            rows = [
                TaskStep(position=i, step_name=s["tool"], reason=s["reason"], status="pending")
                for i, s in enumerate(plan["steps"])
            ]
            task.steps = rows
            await db.commit()

            async def on_step(result: dict) -> None:
                row = rows[result["position"]]
                row.step_name = result["tool"]
                row.status = result["status"]
                row.output = json.dumps(result["output"], default=str)
                await db.commit()

            execution = await execute_plan(plan, user_id=task.user_id, task_id=task_id, on_step=on_step)
            task.status = execution["status"]
            task.summary = execution["summary"]
            await db.commit()
            logger.info("Task %s finished: %s", task_id, task.status)
            return task.status

        except Exception as exc:
            logger.exception("Task %s crashed", task_id)
            await db.rollback()
            task = await _load(db, task_id)
            if task:
                task.status, task.error = TaskStatus.FAILED.value, f"Unexpected error: {exc}"
                await db.commit()
            return TaskStatus.FAILED.value


async def finish_call(task_id: str | None, *, message: str, booked_time: str | None = None,
                      calendar_output: dict | None = None) -> None:
    """Record how a phone call ended on the task that started it.

    Fills in the call step's outcome and resolves the add_to_calendar step that
    was deferred until the call finished.
    """
    if not task_id:
        return
    async with AsyncSessionLocal() as db:
        task = await _load(db, task_id)
        if task is None:
            return
        for step in task.steps:
            if step.step_name == "call_business":
                output = json.loads(step.output or "{}")
                output.update(status="booked" if booked_time else "not_booked", message=message,
                              booked_time=booked_time)
                step.output = json.dumps(output, default=str)
                step.status = "completed" if booked_time else "failed"
            elif step.step_name == "add_to_calendar" and step.status == "deferred":
                if calendar_output is None:
                    step.status = "skipped"
                    step.output = json.dumps({"status": "skipped", "message": "Nothing was booked, so nothing to add"})
                else:
                    step.status = "failed" if calendar_output.get("status") == "error" else "completed"
                    step.output = json.dumps(calendar_output, default=str)

        statuses = [s.status for s in task.steps]
        task.status = (TaskStatus.PARTIAL if "failed" in statuses or "skipped" in statuses
                       else TaskStatus.COMPLETED).value
        task.summary = " → ".join(p for p in [task.summary.split(" → ")[0] if task.summary else "", message] if p)
        await db.commit()
