"""Morning briefing call: an opt-in phone call that reads the user's day to them.

Settings live in the user's memory, so they need no table of their own:
  briefing_call   "on" or "off" (off unless the user turns it on, calls cost Twilio minutes)
  briefing_time   "HH:MM" in settings.TIMEZONE (default BRIEFING_DEFAULT_TIME)
  briefing_last   the date of the last briefing, so each day gets at most one

The worker checks every minute (`run_due`). The call itself runs through
/voice/briefing and /voice/briefing-respond; anything the user asks for on the
call becomes a normal task, which still waits for approval before any call.
"""
import asyncio
import logging
import re
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from app.agents.memory import build_user_context, get_all_preferences, save_preference
from app.core.config import settings
from app.core.public_url import get_public_url
from app.database import AsyncSessionLocal
from app.models import Task, TaskStatus, UserMemory
from app.services import bookings, voice_calls, voices
from app.tools.calendar_tool import check_calendar
from app.tools.calling import article
from app.tools.timeparse import friendly_time, now, tz

logger = logging.getLogger(__name__)

ENABLED_KEY, TIME_KEY, LAST_KEY = "briefing_call", "briefing_time", "briefing_last"
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
ASK = "Want me to change anything? You could say, move my 3pm haircut to 5. Or just say no thanks."
MAX_LISTED = 3


# ── Settings ──────────────────────────────────────────────────────────────────

def _time(value: str | None) -> str:
    return value if value and TIME_RE.match(value) else settings.BRIEFING_DEFAULT_TIME


async def get_settings(user_id: str) -> dict:
    prefs = await get_all_preferences(user_id)
    return {"enabled": prefs.get(ENABLED_KEY) == "on", "time": _time(prefs.get(TIME_KEY)),
            "phone": prefs.get("phone") or None, "last": prefs.get(LAST_KEY)}


async def save_settings(user_id: str, enabled: bool, at: str) -> dict:
    if not TIME_RE.match(at or ""):
        raise ValueError("Use a time like 08:00")
    await save_preference(user_id, ENABLED_KEY, "on" if enabled else "off")
    await save_preference(user_id, TIME_KEY, at)
    return await get_settings(user_id)


def e164(phone: str | None) -> str | None:
    """'(416) 555-0123' → '+14165550123'. North American numbers without a country code get +1."""
    digits = "".join(c for c in phone or "" if c.isdigit())
    if (phone or "").strip().startswith("+") and len(digits) >= 8:
        return f"+{digits}"
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return None


# ── What Jarvis says ──────────────────────────────────────────────────────────

def _spoken_list(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _clock(iso: str) -> str:
    at = datetime.fromisoformat(iso).astimezone(tz())
    return friendly_time(f"{at.hour}:{at.minute:02d}")


async def compose(user_id: str, today: date | None = None) -> str:
    """The briefing, as one spoken paragraph."""
    today = today or now().date()
    context = await build_user_context(user_id)
    name = (context.get("name") or "").split(" ")[0]
    parts = [f"Good morning{f' {name}' if name else ''}, it's Jarvis with your briefing for "
             f"{today:%A}, {today:%B} {today.day}."]

    todays = [b for b in await bookings.list_bookings(user_id) if b.date == today.isoformat()]
    if todays:
        said = [(f"a table for {b.party_size or 2} at {b.business_name}" if b.kind == "reservation"
                 else f"{article(b.service)} at {b.business_name}") + (f" at {b.time}" if b.time else "")
                for b in todays]
        parts.append(f"You have {len(todays)} booking{'s' if len(todays) > 1 else ''} today: {_spoken_list(said)}.")
        for b in todays:
            if b.notes:
                parts.append(f"For {b.business_name}, your note says: {b.notes.rstrip('.')}.")
    else:
        parts.append("Nothing's booked through me today.")

    calendar = await check_calendar({"user_id": user_id, "date": today.isoformat(), "time_range": ""})
    if calendar.get("status") == "success" and not calendar.get("simulated"):
        booked = [b.business_name.lower() for b in todays]
        events = [e for e in calendar.get("busy_slots", [])
                  if not any(name in (e.get("title") or "").lower() for name in booked)]
        if events:
            said = [f"{e.get('title') or 'something'} at {_clock(e['start'])}" for e in events[:MAX_LISTED]]
            more = f", plus {len(events) - MAX_LISTED} more" if len(events) > MAX_LISTED else ""
            parts.append(f"On your calendar: {_spoken_list(said)}{more}.")
        else:
            parts.append("Your calendar is clear.")

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Task.user_request).where(
            Task.user_id == user_id, Task.status == TaskStatus.AWAITING_APPROVAL.value).order_by(Task.created_at))
        waiting = list(result.scalars().all())
    if waiting:
        listed = _spoken_list([w.rstrip(".") for w in waiting[:MAX_LISTED]])
        more = f", and {len(waiting) - MAX_LISTED} more" if len(waiting) > MAX_LISTED else ""
        parts.append(f"{len(waiting)} thing{'s are' if len(waiting) > 1 else ' is'} waiting for your OK in the "
                     f"dashboard: {listed}{more}.")

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Task.user_request).where(
            Task.user_id == user_id, Task.status == TaskStatus.SCHEDULED.value).order_by(Task.created_at))
        scheduled = list(result.scalars().all())
    if scheduled:
        listed = _spoken_list([s.rstrip(".") for s in scheduled[:MAX_LISTED]])
        more = f", and {len(scheduled) - MAX_LISTED} more" if len(scheduled) > MAX_LISTED else ""
        parts.append(f"Once businesses open I'll make the call{'s' if len(scheduled) > 1 else ''} you approved: "
                     f"{listed}{more}.")
    return " ".join(parts)


# ── Calling ───────────────────────────────────────────────────────────────────

async def call_user(user_id: str, today: date | None = None) -> dict:
    """Phone the user with today's briefing, or record a simulated one without Twilio keys."""
    prefs = await get_settings(user_id)
    to_number = e164(prefs["phone"])
    if not to_number:
        return {"status": "skipped", "message": "Save your phone number in Memory to get a briefing call"}
    script = await compose(user_id, today)
    # finished=True: nothing to wrap up afterwards (no task, no booking).
    fields = {"user_id": user_id, "purpose": "briefing", "business_name": "Morning briefing", "to_number": to_number,
              "briefing": script, "finished": True, "voice": await voices.voice_for(user_id)}

    if not settings.twilio_configured:
        call = await voice_calls.create_call(**fields, status="ended", simulated=True,
                                             summary="Simulated briefing, set Twilio keys to get it as a real call")
        await voice_calls.append_turn(call["call_id"], "assistant", script)
        return {"status": "simulated", "call_id": call["call_id"], "message": "Simulated briefing, see Calls"}

    public_url = await get_public_url()
    if not public_url:
        return {"status": "error", "message": "No public URL for Twilio webhooks, set PUBLIC_URL or run ngrok"}
    call = await voice_calls.create_call(**fields, status="queued")
    cid = call["call_id"]

    from twilio.rest import Client

    def dial():
        return Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN).calls.create(
            to=to_number, from_=settings.TWILIO_PHONE_NUMBER, method="POST",
            url=f"{public_url}/voice/briefing?cid={cid}",
            status_callback=f"{public_url}/voice/status-callback?cid={cid}",
            status_callback_event=["initiated", "ringing", "answered", "completed"], status_callback_method="POST",
            time_limit=10 * 60,
        )

    try:
        twilio_call = await asyncio.to_thread(dial)
    except Exception as exc:
        logger.error("Briefing call failed: %s", exc)
        await voice_calls.update_call(cid, status="failed")
        return {"status": "error", "message": f"Could not place the call: {exc}"}
    await voice_calls.update_call(cid, call_sid=twilio_call.sid, status="calling")
    return {"status": "calling", "call_id": cid, "message": "Calling you with your briefing"}


async def due_users(at: datetime) -> list[str]:
    """Users whose briefing time has come today (within the grace period) and who haven't had one yet."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UserMemory).where(UserMemory.key.in_((ENABLED_KEY, TIME_KEY, LAST_KEY))))
        prefs: dict[str, dict[str, str]] = {}
        for row in result.scalars().all():
            prefs.setdefault(row.user_id, {})[row.key] = row.value

    due = []
    for user_id, p in prefs.items():
        if p.get(ENABLED_KEY) != "on" or p.get(LAST_KEY) == at.date().isoformat():
            continue
        hour, minute = map(int, _time(p.get(TIME_KEY)).split(":"))
        scheduled = datetime.combine(at.date(), time(hour, minute), tzinfo=at.tzinfo)
        if scheduled <= at < scheduled + timedelta(minutes=settings.BRIEFING_GRACE_MINUTES):
            due.append(user_id)
    return due


async def run_due(at: datetime | None = None) -> list[dict]:
    """Worker entry point: brief everyone who is due. Returns each call's result."""
    at = at or now()
    results = []
    for user_id in await due_users(at):
        # Mark first, so a crash or a slow call never means two briefings in one morning.
        await save_preference(user_id, LAST_KEY, at.date().isoformat())
        try:
            results.append(await call_user(user_id, at.date()))
        except Exception:
            logger.exception("Briefing for user %s failed", user_id)
    if results:
        logger.info("Sent %d morning briefing(s)", len(results))
    return results


# ── Replies on the call ───────────────────────────────────────────────────────

# Words that make up a "nothing to change" reply. Every word has to be one of
# these, so "no, cancel my 3pm" is a request, not a goodbye.
_DONE_WORDS = {
    "no", "nope", "nah", "nothing", "else", "to", "change", "thanks", "thank", "you", "i'm", "im", "i", "am",
    "good", "all", "that's", "thats", "that", "is", "it", "fine", "okay", "ok", "great", "sounds", "perfect",
    "cheers", "bye", "goodbye", "jarvis", "have", "a", "nice", "day",
}


def is_done(heard: str) -> bool:
    """'No thanks', 'that's all', 'bye': answers that mean there's nothing to change."""
    words = re.sub(r"[^\w' ]", " ", heard.lower()).split()
    return bool(words) and all(w in _DONE_WORDS for w in words)


async def create_task(user_id: str, request: str) -> str:
    """A spoken request becomes a normal task; the API queues it like one typed in the dashboard."""
    async with AsyncSessionLocal() as db:
        task = Task(user_id=user_id, user_request=request[:1000], status=TaskStatus.QUEUED.value)
        db.add(task)
        await db.commit()
        return str(task.id)
