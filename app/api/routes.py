import asyncio
import hashlib
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agents.memory import delete_preference, get_all_preferences, save_preference
from app.core import heartbeat, ratelimit
from app.core.config import settings
from app.core.public_url import get_public_url
from app.database import get_db
from app.models import Task, TaskStatus, User
from app.models.models import utcnow
from app.tools.calendar_tool import set_event_notes
from app.tools.timeparse import parse_date
from app.services.auth_service import get_current_user
from app.services import bookings, briefing, calendar_feed, screening, voices
from app.services.task_runner import approve_task, decline_task, run_task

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
    # A double click or a resent form shouldn't become two tasks (and two calls).
    fingerprint = hashlib.sha256(" ".join(body.user_input.lower().split()).encode()).hexdigest()[:16]
    first, _ = await ratelimit.allow("command-dupe", f"{user['sub']}:{fingerprint}", 1, DUPLICATE_WINDOW)
    if not first and (earlier := await _recent_same_request(db, user["sub"], body.user_input)):
        return {"task_id": str(earlier.id), "status": earlier.status, "request": earlier.user_request,
                "duplicate": True}

    await ratelimit.enforce(
        "command", user["sub"], settings.COMMAND_RATE_LIMIT, settings.COMMAND_RATE_WINDOW,
        "You've sent a lot of requests, give Jarvis a few minutes",
    )
    task = Task(user_id=user["sub"], user_request=body.user_input, status=TaskStatus.QUEUED.value)
    db.add(task)
    await db.commit()
    await _queue(request, background, str(task.id))
    return {"task_id": str(task.id), "status": TaskStatus.QUEUED.value, "request": body.user_input}


# Seconds in which the same request again counts as a duplicate.
DUPLICATE_WINDOW = 10


async def _recent_same_request(db: AsyncSession, user_id: str, text: str) -> Task | None:
    """The task a duplicate request refers to. The first one may still be committing, so look a few times."""
    since = utcnow() - timedelta(seconds=DUPLICATE_WINDOW)
    wanted = " ".join(text.lower().split())
    for attempt in range(5):
        rows = (await db.execute(
            select(Task).where(Task.user_id == user_id, Task.created_at >= since).order_by(Task.created_at.desc())
        )).scalars().all()
        for task in rows:
            if " ".join(task.user_request.lower().split()) == wanted:
                # Asking again after it failed is a retry, not a duplicate.
                return None if task.status in (TaskStatus.FAILED.value, TaskStatus.PARTIAL.value) else task
        await asyncio.sleep(0.1)
    return None


async def _queue(request: Request, background: BackgroundTasks, task_id: str) -> None:
    """Run a task on the worker, or in this process when the queue or the worker is down."""
    arq = getattr(request.app.state, "arq", None)
    if arq is not None and await heartbeat.worker_alive() is False:
        logger.warning("No worker heartbeat, running task %s in the API process", task_id)
        arq = None
    if arq is not None:
        try:
            await arq.enqueue_job("run_agent_task", task_id)
            return
        except Exception as exc:
            logger.warning("Could not enqueue task (%s), running it in-process", exc)
    background.add_task(run_task, task_id)


async def _owned_task(task_id: uuid.UUID, user_id: str, db: AsyncSession) -> Task:
    result = await db.execute(
        select(Task).options(selectinload(Task.steps)).where(Task.id == task_id, Task.user_id == user_id)
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/tasks", tags=["tasks"])
async def list_tasks(
    limit: int = Query(30, ge=1, le=100),
    q: str | None = Query(None, max_length=100, description="Words in the request or goal"),
    before: datetime | None = Query(None, description="Only tasks created before this time (for paging)"),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    query = select(Task).options(selectinload(Task.steps)).where(Task.user_id == user["sub"])
    if q and q.strip():
        pattern = _like(q.strip().lower())
        query = query.where(or_(func.lower(Task.user_request).like(pattern, escape="\\"),
                                func.lower(Task.goal).like(pattern, escape="\\")))
    if before is not None:
        # Stored as naive UTC.
        if before.tzinfo is not None:
            before = before.astimezone(timezone.utc).replace(tzinfo=None)
        query = query.where(Task.created_at < before)
    result = await db.execute(query.order_by(Task.created_at.desc()).limit(limit))
    return [t.to_dict() for t in result.scalars().all()]


@router.get("/tasks/{task_id}", tags=["tasks"])
async def get_task(task_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    return (await _owned_task(task_id, user["sub"], db)).to_dict()


@router.delete("/tasks/{task_id}", status_code=204, tags=["tasks"])
async def delete_task(task_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    await db.delete(await _owned_task(task_id, user["sub"], db))
    await db.commit()


class ApproveRequest(BaseModel):
    """Optional: a different day and/or time for a booking or moving call."""
    date: str | None = Field(default=None, max_length=40)
    time: str | None = Field(default=None, max_length=40)


@router.post("/tasks/{task_id}/approve", status_code=202, tags=["tasks"])
async def approve(task_id: uuid.UUID, background: BackgroundTasks, body: ApproveRequest | None = None,
                  db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    """Let Jarvis place the call the task is waiting on."""
    task = await _owned_task(task_id, user["sub"], db)
    if task.status != TaskStatus.AWAITING_APPROVAL.value:
        raise HTTPException(status_code=409, detail="This task isn't waiting for approval")
    date = (body.date or "").strip() if body else ""
    time = (body.time or "").strip() if body else ""
    if date:
        try:
            date = parse_date(date).isoformat()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    background.add_task(approve_task, str(task_id), date or None, time or None)
    return {"task_id": str(task_id), "status": "approved"}


@router.post("/tasks/{task_id}/decline", tags=["tasks"])
async def decline(task_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    task = await _owned_task(task_id, user["sub"], db)
    if task.status not in (TaskStatus.AWAITING_APPROVAL.value, TaskStatus.SCHEDULED.value):
        raise HTTPException(status_code=409, detail="This task isn't waiting for approval")
    await decline_task(str(task_id))
    return {"task_id": str(task_id), "status": "declined"}


class BookQuoteRequest(BaseModel):
    date: str = Field(min_length=1, max_length=40)
    time: str = Field(min_length=1, max_length=40)


@router.post("/tasks/{task_id}/quotes/{index}/book", status_code=202, tags=["tasks"])
async def book_from_quote(task_id: uuid.UUID, index: int, body: BookQuoteRequest, request: Request,
                          background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                          user: dict = Depends(get_current_user)):
    """Book with one of the places Jarvis got a quote from."""
    task = await _owned_task(task_id, user["sub"], db)
    step = next((s for s in task.steps if s.step_name == "get_quotes"), None)
    output = step.to_dict()["output"] if step else {}
    quotes = output.get("quotes") if isinstance(output, dict) else None
    if not quotes or not 0 <= index < len(quotes) or quotes[index].get("status") != "quoted":
        raise HTTPException(status_code=404, detail="Quote not found")
    quote = quotes[index]
    quote_step = next((s for s in (task.plan or {}).get("steps", []) if s.get("tool") == "get_quotes"), {})
    service = quote_step.get("params", {}).get("service") or "appointment"
    booking = Task(
        user_id=user["sub"], status=TaskStatus.QUEUED.value,
        user_request=f"Book {service} with {quote['business']}",
        plan={"goal": f"Book {service} with {quote['business']} ({quote.get('price') or 'quoted'})", "steps": [
            {"tool": "check_calendar", "reason": "Make sure you're free", "params": {"date": body.date, "time_range": body.time}},
            {"tool": "call_business", "reason": "Book at the quoted price", "params": {
                "business_name": quote["business"], "phone_number": quote.get("phone_number"),
                "address": quote.get("address"), "service": service, "date": body.date, "time": body.time,
                "notes": f"They quoted {quote['price']} earlier." if quote.get("price") else None}},
            {"tool": "add_to_calendar", "reason": "Save it", "params": {}},
        ]},
    )
    db.add(booking)
    await db.commit()
    await _queue(request, background, str(booking.id))
    return {"task_id": str(booking.id), "status": TaskStatus.QUEUED.value}


# ── Bookings ──────────────────────────────────────────────────────────────────

class RescheduleRequest(BaseModel):
    date: str = Field(min_length=1, max_length=40)
    time: str = Field(min_length=1, max_length=40)


@router.get("/bookings", tags=["bookings"])
async def list_bookings(include_past: bool = False, user: dict = Depends(get_current_user)):
    return [b.to_dict() for b in await bookings.list_bookings(user["sub"], include_past)]


async def _booking_task(request, background, db, user, booking_id, tool, label, params) -> dict:
    booking = await bookings.get_booking(user["sub"], booking_id)
    if booking is None or booking.status != "confirmed":
        raise HTTPException(status_code=404, detail="Booking not found")
    task = Task(
        user_id=user["sub"], status=TaskStatus.QUEUED.value,
        user_request=f"{label} my {booking.service} at {booking.business_name}",
        plan={"goal": f"{label} your {booking.service}",
              "steps": [{"tool": tool, "reason": f"{label} with the business", "params": {"booking_id": booking_id, **params}}]},
    )
    db.add(task)
    await db.commit()
    await _queue(request, background, str(task.id))
    return {"task_id": str(task.id), "status": TaskStatus.QUEUED.value}


@router.post("/bookings/{booking_id}/cancel", status_code=202, tags=["bookings"])
async def cancel_booking(booking_id: str, request: Request, background: BackgroundTasks,
                         db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    return await _booking_task(request, background, db, user, booking_id, "cancel_booking", "Cancel", {})


@router.post("/bookings/{booking_id}/reschedule", status_code=202, tags=["bookings"])
async def reschedule_booking(booking_id: str, body: RescheduleRequest, request: Request, background: BackgroundTasks,
                             db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    return await _booking_task(request, background, db, user, booking_id, "reschedule_booking", "Move",
                               {"date": body.date, "time": body.time})


async def _feed_url(token: str) -> str:
    return f"{(await get_public_url()).rstrip('/')}/calendar/{token}.ics"


@router.get("/bookings/calendar-feed", tags=["bookings"])
async def calendar_feed_link(db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    """The private link calendar apps subscribe to. Made on first request."""
    account = await db.get(User, uuid.UUID(user["sub"]))
    if not account.calendar_feed_token:
        account.calendar_feed_token = calendar_feed.new_token()
        await db.commit()
    return {"url": await _feed_url(account.calendar_feed_token)}


@router.post("/bookings/calendar-feed/reset", tags=["bookings"])
async def reset_calendar_feed(db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    """New secret link; calendars subscribed to the old one stop updating."""
    account = await db.get(User, uuid.UUID(user["sub"]))
    account.calendar_feed_token = calendar_feed.new_token()
    await db.commit()
    return {"url": await _feed_url(account.calendar_feed_token)}


@router.get("/calendar/{token}.ics", tags=["bookings"], include_in_schema=False)
async def calendar_feed_ics(token: str, request: Request):
    # No sign-in here, so cap lookups per network; calendar apps poll far less than this.
    await ratelimit.enforce("calendar-feed", ratelimit.client_ip(request), settings.CALENDAR_FEED_RATE_LIMIT, 60,
                            "Too many calendar requests, try again in a minute")
    account = await calendar_feed.user_for_token(token)
    if account is None:
        raise HTTPException(status_code=404, detail="Calendar not found")
    return Response(
        await calendar_feed.render(str(account.id)),
        media_type="text/calendar; charset=utf-8",
        headers={"Cache-Control": "private, max-age=300", "Content-Disposition": 'inline; filename="jarvis.ics"'},
    )


class NotesRequest(BaseModel):
    notes: str = Field(default="", max_length=500)


@router.put("/bookings/{booking_id}/notes", tags=["bookings"])
async def booking_notes(booking_id: str, body: NotesRequest, user: dict = Depends(get_current_user)):
    """Your own note on a booking; empty clears it. Shown in Upcoming and the calendar feed."""
    booking = await bookings.set_notes(user["sub"], booking_id, body.notes)
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    result = booking.to_dict()
    if booking.calendar_event_id:
        # Best effort: the note is saved either way.
        synced = await set_event_notes(user["sub"], booking.calendar_event_id, booking.notes)
        result["calendar_updated"] = synced["status"] == "updated"
    return result


class RepeatRequest(BaseModel):
    every_weeks: int = Field(ge=1, le=52)


@router.post("/bookings/{booking_id}/repeat", tags=["bookings"])
async def start_repeating(booking_id: str, body: RepeatRequest, user: dict = Depends(get_current_user)):
    """Repeat this booking every N weeks. Each next one waits for your OK before Jarvis calls."""
    booking = await bookings.start_repeating(user["sub"], booking_id, body.every_weeks)
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking.to_dict()


@router.post("/bookings/{booking_id}/stop-repeating", tags=["bookings"])
async def stop_repeating(booking_id: str, user: dict = Depends(get_current_user)):
    """Keep this booking but stop Jarvis preparing the next one in its series."""
    booking = await bookings.stop_repeating(user["sub"], booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking.to_dict()


@router.get("/regulars", tags=["bookings"])
async def list_regulars(user: dict = Depends(get_current_user)):
    """The place the user last booked for each service. Jarvis calls these first."""
    return await bookings.list_regulars(user["sub"])


@router.delete("/regulars/{service}", tags=["bookings"])
async def forget_regular(service: str, user: dict = Depends(get_current_user)):
    if not await bookings.forget_regular(user["sub"], service):
        raise HTTPException(status_code=404, detail="No regular for that service")
    return {"status": "forgotten", "service": service}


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


# ── Voice ─────────────────────────────────────────────────────────────────────

class VoiceRequest(BaseModel):
    voice_id: str = Field(min_length=1, max_length=64)


@router.get("/voices", tags=["voice"])
async def list_voices(user: dict = Depends(get_current_user)):
    return {"voices": await voices.list_voices(), "selected": await voices.voice_for(user["sub"]),
            "usage": await voices.usage()}


@router.put("/voices/selected", tags=["voice"])
async def choose_voice(body: VoiceRequest, user: dict = Depends(get_current_user)):
    if not await voices.set_voice(user["sub"], body.voice_id):
        raise HTTPException(status_code=422, detail="That voice isn't available")
    return {"selected": body.voice_id}


# ── Call screening ────────────────────────────────────────────────────────────

class ScreenRuleRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=30)
    action: str = Field(pattern="^(allow|block)$")
    label: str | None = Field(default=None, max_length=100)


@router.get("/screening", tags=["voice"])
async def screening_settings(user: dict = Depends(get_current_user)):
    """Whether this account's calls are screened, and its allow/block list."""
    return {
        "enabled": settings.CALL_SCREENING,
        "owner": await screening.owner_id() == user["sub"],
        "number": settings.TWILIO_PHONE_NUMBER or None,
        "rules": [r.to_dict() for r in await screening.list_rules(user["sub"])],
    }


@router.post("/screening/rules", tags=["voice"])
async def add_screen_rule(body: ScreenRuleRequest, user: dict = Depends(get_current_user)):
    try:
        rule = await screening.set_rule(user["sub"], body.phone, body.action, body.label)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return rule.to_dict()


@router.delete("/screening/rules/{rule_id}", status_code=204, tags=["voice"])
async def delete_screen_rule(rule_id: str, user: dict = Depends(get_current_user)):
    if not await screening.delete_rule(user["sub"], rule_id):
        raise HTTPException(status_code=404, detail="Rule not found")


# ── Morning briefing ──────────────────────────────────────────────────────────

class BriefingRequest(BaseModel):
    enabled: bool
    time: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


async def _briefing_settings(user_id: str) -> dict:
    prefs = await briefing.get_settings(user_id)
    return {"enabled": prefs["enabled"], "time": prefs["time"], "has_phone": bool(briefing.e164(prefs["phone"])),
            "timezone": settings.TIMEZONE, "real_calls": settings.twilio_configured}


@router.get("/briefing", tags=["briefing"])
async def get_briefing(user: dict = Depends(get_current_user)):
    return await _briefing_settings(user["sub"])


@router.put("/briefing", tags=["briefing"])
async def set_briefing(body: BriefingRequest, user: dict = Depends(get_current_user)):
    """Turn the morning briefing call on or off and choose its time."""
    if body.enabled and not briefing.e164((await briefing.get_settings(user["sub"]))["phone"]):
        raise HTTPException(status_code=422, detail="Save your phone number in Memory first, so Jarvis knows where to call")
    await briefing.save_settings(user["sub"], body.enabled, body.time)
    return await _briefing_settings(user["sub"])


@router.get("/briefing/preview", tags=["briefing"])
async def preview_briefing(user: dict = Depends(get_current_user)):
    """What Jarvis would say if it called right now (no call is placed)."""
    return {"script": await briefing.compose(user["sub"]), "ask": briefing.ASK}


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
        "call_approval": settings.REQUIRE_CALL_APPROVAL,
        "google_sign_in": settings.google_oauth_configured,
        # Off means anyone who finds the public URL could fake call events.
        "webhook_signatures": settings.VALIDATE_TWILIO_SIGNATURE,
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
