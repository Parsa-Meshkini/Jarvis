import logging
import re
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agents.memory import delete_preference, get_all_preferences, save_preference
from app.core.config import settings
from app.database import get_db
from app.models import Task, TaskStatus
from app.services.auth_service import get_current_user
from app.services.task_runner import run_task

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Tasks ─────────────────────────────────────────────────────────────────────

class CommandRequest(BaseModel):
    user_input: str = Field(min_length=1, max_length=1000)

    @field_validator("user_input")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Command cannot be blank")
        return value.strip()


@router.post("/command", status_code=202, tags=["tasks"])
async def command(
    body: CommandRequest,
    request: Request,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    task = Task(user_id=user["sub"], user_request=body.user_input, status=TaskStatus.QUEUED.value)
    db.add(task)
    await db.commit()
    task_id = str(task.id)

    arq = getattr(request.app.state, "arq", None)
    queued = False
    if arq is not None:
        try:
            await arq.enqueue_job("run_agent_task", task_id)
            queued = True
        except Exception as exc:
            logger.warning("Could not enqueue task (%s) — running it in-process", exc)
    if not queued:
        background.add_task(run_task, task_id)

    return {"task_id": task_id, "status": TaskStatus.QUEUED.value, "request": body.user_input}


async def _owned_task(task_id: uuid.UUID, user_id: str, db: AsyncSession) -> Task:
    result = await db.execute(
        select(Task).options(selectinload(Task.steps)).where(Task.id == task_id, Task.user_id == user_id)
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.get("/tasks", tags=["tasks"])
async def list_tasks(
    limit: int = Query(30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    result = await db.execute(
        select(Task)
        .options(selectinload(Task.steps))
        .where(Task.user_id == user["sub"])
        .order_by(Task.created_at.desc())
        .limit(limit)
    )
    return [t.to_dict() for t in result.scalars().all()]


@router.get("/tasks/{task_id}", tags=["tasks"])
async def get_task(task_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    return (await _owned_task(task_id, user["sub"], db)).to_dict()


@router.delete("/tasks/{task_id}", status_code=204, tags=["tasks"])
async def delete_task(task_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    await db.delete(await _owned_task(task_id, user["sub"], db))
    await db.commit()


# ── Memory ────────────────────────────────────────────────────────────────────

_KEY_RE = re.compile(r"^[a-z0-9_]{1,50}$")


class MemoryRequest(BaseModel):
    key: str
    value: str = Field(min_length=1, max_length=500)

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        value = value.strip().lower().replace(" ", "_")
        if not _KEY_RE.match(value):
            raise ValueError("Keys use lowercase letters, numbers and underscores (max 50)")
        return value

    @field_validator("value")
    @classmethod
    def _value(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value cannot be blank")
        return value.strip()


@router.get("/memory", tags=["memory"])
async def get_memory(user: dict = Depends(get_current_user)):
    return {"preferences": await get_all_preferences(user["sub"])}


@router.post("/memory", tags=["memory"])
async def set_memory(body: MemoryRequest, user: dict = Depends(get_current_user)):
    await save_preference(user["sub"], body.key, body.value)
    return {"status": "saved", "key": body.key, "value": body.value}


@router.delete("/memory/{key}", tags=["memory"])
async def delete_memory(key: str, user: dict = Depends(get_current_user)):
    if not await delete_preference(user["sub"], key):
        raise HTTPException(status_code=404, detail="No preference with that key")
    return {"status": "deleted", "key": key}


# ── Integrations ──────────────────────────────────────────────────────────────

@router.get("/integrations", tags=["meta"])
async def integrations(user: dict = Depends(get_current_user)):
    """Which integrations are live. Anything not configured runs in simulated mode."""
    return {
        "ai": settings.openai_configured,
        "maps": settings.maps_configured,
        "calendar": settings.service_calendar_configured or settings.google_oauth_configured,
        "calls": settings.twilio_configured,
        "real_business_calls": settings.twilio_configured and settings.ALLOW_REAL_BUSINESS_CALLS
                               and not settings.TEST_BUSINESS_PHONE,
        "voice": bool(settings.ELEVENLABS_API_KEY),
        "google_sign_in": settings.google_oauth_configured,
    }


# ── Debug ─────────────────────────────────────────────────────────────────────

class CallTestRequest(BaseModel):
    business_name: str = Field(min_length=1, max_length=100)
    phone_number: str = Field(min_length=7, max_length=20)
    service: str = "haircut"
    date: str = "tomorrow"
    preferred_time: str = "afternoon"


if settings.DEBUG:
    @router.post("/test-call", tags=["debug"])
    async def test_call(body: CallTestRequest, user: dict = Depends(get_current_user)):
        """Place a booking call directly, without the planner. Only available with DEBUG=true."""
        from app.tools.calling import call_business

        return await call_business({
            "business_name": body.business_name,
            "phone_number": body.phone_number,
            "service": body.service,
            "date": body.date,
            "time": body.preferred_time,
            "user_id": user["sub"],
        })
