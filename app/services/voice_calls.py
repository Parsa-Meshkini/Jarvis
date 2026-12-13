"""State for phone calls, shared by the API and the worker through Redis.

One JSON record per call, keyed by our own call id (Twilio's CallSid is stored
inside it). Falls back to an in-process dict when Redis is unavailable, which
only works when the API and the worker are the same process.
"""
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.core.redis import get_redis

DAY = 24 * 3600
# Phases of a "hold for me" call, set by the hold flow rather than by Twilio.
HOLD_PHASES = {"in-menu", "on-hold", "human-check", "transferring", "connected"}
ACTIVE_STATUSES = {"queued", "initiated", "ringing", "answered", "in-progress", "calling"} | HOLD_PHASES
# Messages from screened calls are kept at least this long, whatever CALL_HISTORY_DAYS says.
MIN_KEEP_SECONDS = {"screen": 30 * DAY}
# An inbound call with no webhook for this long has been hung up.
INBOUND_IDLE_SECONDS = 2 * 60

_memory: dict[str, dict[str, Any]] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _key(call_id: str) -> str:
    return f"call:{call_id}"


def _user_key(user_id: str) -> str:
    return f"calls:user:{user_id}"


async def _write(call: dict[str, Any]) -> None:
    call["updated_at"] = _now()
    redis = await get_redis()
    if redis is None:
        _memory[call["call_id"]] = call
        return
    ttl = max(settings.CALL_HISTORY_DAYS, 1) * DAY
    ttl = max(ttl, MIN_KEEP_SECONDS.get(call.get("purpose"), 0))
    await redis.set(_key(call["call_id"]), json.dumps(call), ex=ttl)
    if call.get("user_id"):
        user_key = _user_key(call["user_id"])
        await redis.sadd(user_key, call["call_id"])
        # Never shorten the index's life: it may list a longer-lived call.
        await redis.expire(user_key, max(ttl, await redis.ttl(user_key)))


async def create_call(**fields: Any) -> dict[str, Any]:
    call = {
        "call_id": uuid.uuid4().hex,
        "call_sid": None,
        "user_id": None,
        "direction": "outbound",
        "status": "queued",
        "business_name": "",
        "service": "",
        "date": "",
        "time": "",
        "client_name": "",
        "booked_time": None,
        "slots": {},
        "transcript": [],
        "created_at": _now(),
    }
    call.update(fields)
    await _write(call)
    return call


async def get_call(call_id: str | None) -> dict[str, Any] | None:
    if not call_id:
        return None
    redis = await get_redis()
    if redis is None:
        return _memory.get(call_id)
    data = await redis.get(_key(call_id))
    return json.loads(data) if data else None


async def update_call(call_id: str, **patch: Any) -> dict[str, Any] | None:
    call = await get_call(call_id)
    if call is None:
        return None
    call.update(patch)
    await _write(call)
    return call


async def append_turn(call_id: str, role: str, content: str) -> dict[str, Any] | None:
    call = await get_call(call_id)
    if call is None:
        return None
    call["transcript"].append({"role": role, "content": content, "at": _now()})
    await _write(call)
    return call


async def list_calls(user_id: str, active_only: bool = False) -> list[dict[str, Any]]:
    redis = await get_redis()
    if redis is None:
        calls = [c for c in _memory.values() if c.get("user_id") == user_id]
    else:
        ids = await redis.smembers(_user_key(user_id))
        calls = [c for c in [await get_call(i) for i in ids] if c]
    if active_only:
        calls = [c for c in calls if status_of(c) in ACTIVE_STATUSES]
    return sorted(calls, key=lambda c: c.get("created_at", ""), reverse=True)


async def delete_user_calls(user_id: str) -> int:
    """Remove every call record (and transcript) that belongs to the user."""
    calls = await list_calls(user_id)
    redis = await get_redis()
    if redis is None:
        for call in calls:
            _memory.pop(call["call_id"], None)
    else:
        if calls:
            await redis.delete(*[_key(c["call_id"]) for c in calls])
        await redis.delete(_user_key(user_id))
    return len(calls)


def status_of(call: dict[str, Any]) -> str | None:
    """The call's status, treating an inbound call that went quiet as ended.

    Inbound calls get no status callback, so a caller hanging up mid-call
    would otherwise leave the record "in-progress" until it expires.
    """
    status = call.get("status")
    if status not in ACTIVE_STATUSES or call.get("direction") != "inbound":
        return status
    try:
        updated = datetime.fromisoformat(call["updated_at"])
    except (KeyError, TypeError, ValueError):
        return status
    return "ended" if (datetime.now(timezone.utc) - updated).total_seconds() > INBOUND_IDLE_SECONDS else status


def summarize(call: dict[str, Any]) -> dict[str, Any]:
    """The fields the dashboard needs, without internal slot state."""
    transcript = call.get("transcript") or []
    status = status_of(call)
    return {
        "call_id": call["call_id"],
        "direction": call.get("direction"),
        "purpose": call.get("purpose", "book"),
        "status": status,
        "summary": call.get("summary"),
        "answer": call.get("answer"),
        "active": status in ACTIVE_STATUSES,
        "business": call.get("business_name"),
        "service": call.get("service"),
        "date": call.get("date"),
        "booked_time": call.get("booked_time"),
        "on_hold_since": call.get("hold_started_at"),
        "offers": call.get("offers") or [],
        # Screened inbound calls
        "caller": call.get("caller_number"),
        "caller_name": call.get("caller_name"),
        "reason": call.get("reason"),
        "message": call.get("message"),
        "callback": call.get("callback"),
        "category": call.get("category"),
        "turns": len(transcript),
        "last_message": transcript[-1]["content"] if transcript else "",
        "created_at": call.get("created_at"),
        "updated_at": call.get("updated_at"),
    }


def reset_memory_store() -> None:
    """Test helper."""
    _memory.clear()
