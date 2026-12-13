"""Phone-call tools: book, ask a question, get quotes, check stock, reschedule, cancel, hold for me, lower my bill.

Each tool prepares the call details, then either places a real Twilio call
(the conversation runs in app/services/call_flow.py via webhooks) or, without
Twilio keys, returns a clearly simulated result.
"""
import asyncio
import logging
import uuid
from datetime import datetime, time, timedelta

from app.agents.memory import build_user_context
from app.core import ratelimit
from app.core.config import settings
from app.core.public_url import get_public_url
from app.database import AsyncSessionLocal
from app.models import User
from app.services import bookings, voice_calls, voices
from app.services.hold_flow import HOLD_PURPOSES, e164
from app.tools.timeparse import friendly_time, now, parse_date

logger = logging.getLogger(__name__)

RESERVATION_WORDS = {"table", "reservation", "dinner", "lunch", "brunch", "breakfast"}
CALL_TOOLS = ("call_business", "ask_business", "get_quotes", "check_stock", "reschedule_booking", "cancel_booking",
              "hold_for_me", "lower_my_bill")


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _client_name(user_id: str | None) -> str:
    context = await build_user_context(user_id)
    if context.get("name"):
        return context["name"]
    if user_id:
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, uuid.UUID(str(user_id)))
                if user:
                    return user.name.split()[0]
        except (ValueError, TypeError):
            pass
    return ""


def _destination(found_number: str | None) -> tuple[str | None, str]:
    """Which number to dial, and why."""
    if settings.TEST_BUSINESS_PHONE:
        return settings.TEST_BUSINESS_PHONE, "your test number"
    if found_number and settings.ALLOW_REAL_BUSINESS_CALLS:
        return found_number, found_number
    if found_number:
        return None, "Calling real businesses is turned off, set ALLOW_REAL_BUSINESS_CALLS=true or TEST_BUSINESS_PHONE"
    return None, "No phone number was found for this business"


def _int(value) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def article(noun: str) -> str:
    """'oil change' → 'an oil change', 'haircut' → 'a haircut'."""
    return f"{'an' if noun[:1].lower() in 'aeiou' else 'a'} {noun}"


def spoken_day(value: str | None) -> str:
    try:
        day = parse_date(value)
    except ValueError:
        return value or "tomorrow"
    return day.strftime("%a %b ") + str(day.day)


# ── Preparing a call ──────────────────────────────────────────────────────────

def _places_to_call(params: dict, one_per_business: bool) -> list[dict]:
    """The places from search_places to call one after another (top pick first), with a phone number."""
    found = [{"name": params.get("business_name"), "phone_number": params.get("phone_number"),
              "address": params.get("address")}] + list(params.get("alternatives") or [])
    reachable = [p for p in found if p.get("name") and (p.get("phone_number") or settings.TEST_BUSINESS_PHONE)]
    count = max(1, min(_int(params.get("count")) or 3, 5))
    if not one_per_business:
        numbers, places = set(), []
        for place in reachable:
            number = place.get("phone_number") or place["name"]
            if number not in numbers:
                numbers.add(number)
                places.append(place)
        return places[:count]
    # Branches of one chain usually quote the same price, compare different businesses first.
    seen, distinct, repeats = set(), [], []
    for place in reachable:
        key = place["name"].lower().strip()
        (repeats if key in seen else distinct).append(place)
        seen.add(key)
    # A second branch of a chain adds nothing once there are two different businesses to compare.
    return (distinct if len(distinct) >= 2 else distinct + repeats)[:count]


async def prepare(tool: str, params: dict) -> dict:
    """The call record fields for a tool invocation, or {"status": "error"/"skipped", ...}."""
    user_id = params.get("user_id")
    common = {"user_id": user_id, "task_id": params.get("task_id"), "step_position": params.get("step_position"),
              "time_changed": bool(params.get("time_changed"))}

    if tool == "get_quotes":
        places = _places_to_call(params, one_per_business=True)
        question = (params.get("question") or "").strip()
        if not places:
            return {"status": "skipped", "message": "No places with a phone number to call"}
        if not question:
            return {"status": "error", "message": "No question to ask"}
        first = places[0]
        return {
            **common, "purpose": "quote", "question": question,
            "service": params.get("service") or "quote",
            "business_name": first["name"], "business_phone": first.get("phone_number"), "address": first.get("address"),
            "date": params.get("date"), "time": friendly_time(params.get("time")),
            "quote_queue": places[1:], "quotes": [], "quote_total": len(places), "alternatives": [],
        }

    if tool == "check_stock":
        # Branches of one chain stock differently, so every store counts here.
        places = _places_to_call(params, one_per_business=False)
        item = (params.get("item") or params.get("service") or "").strip()
        if not places:
            return {"status": "skipped", "message": "No stores with a phone number to call"}
        if not item:
            return {"status": "error", "message": "No item to ask about"}
        first = places[0]
        return {
            **common, "purpose": "stock", "item": item, "service": item,
            "question": (params.get("question") or "").strip() or f"do you have {item} in stock?",
            "business_name": first["name"], "business_phone": first.get("phone_number"), "address": first.get("address"),
            "quote_queue": places[1:], "quotes": [], "quote_total": len(places), "alternatives": [],
        }

    if tool == "hold_for_me":
        business = params.get("business_name") or params.get("name")
        if not business:
            return {"status": "skipped", "message": "No company was found to call"}
        user_phone = e164((await build_user_context(user_id)).get("phone"))
        if not user_phone:
            return {"status": "error", "message": "I need your phone number to connect you, add it in Memory "
                                                  "as “phone” and try again"}
        return {
            **common, "purpose": "hold", "business_name": business, "business_phone": params.get("phone_number"),
            "address": params.get("address"), "reason": (params.get("reason") or "").strip(),
            "user_phone": user_phone, "alternatives": [],
        }

    if tool == "lower_my_bill":
        business = params.get("business_name") or params.get("name")
        if not business:
            return {"status": "skipped", "message": "No company was found to call"}
        service = (params.get("service") or "").strip() or "monthly"
        return {
            **common, "purpose": "bills", "business_name": business, "business_phone": params.get("phone_number"),
            "address": params.get("address"), "service": service,
            "current_bill": (str(params.get("current_bill") or "")).strip() or None,
            "reason": f"Lower the {service} bill: reach billing, loyalty or retention (often under cancelling service)",
            # Optional: only needed if they want to verify the account holder.
            "user_phone": e164((await build_user_context(user_id)).get("phone")),
            "alternatives": [], "offers": [],
        }

    if tool in ("call_business", "ask_business"):
        business = params.get("business_name") or params.get("name")
        if not business:
            return {"status": "skipped", "message": "No business was found to call"}
        party = _int(params.get("party_size"))
        fields = {
            **common,
            "business_name": business,
            "business_phone": params.get("phone_number"),
            "address": params.get("address"),
            "date": params.get("date") or "tomorrow",
            "time": friendly_time(params.get("time") or params.get("time_preference")) or "afternoon",
            "alternatives": params.get("alternatives") or [],
            "attempt": _int(params.get("attempt")) or 1,
        }
        if tool == "ask_business":
            question = (params.get("question") or "").strip()
            if not question:
                return {"status": "error", "message": "No question to ask"}
            return {**fields, "purpose": "inquire", "question": question, "alternatives": []}
        service = (params.get("service") or "").lower()
        # Only restaurant tables are reservations, the planner sometimes adds party_size to haircuts.
        kind = "reservation" if params.get("kind") == "reservation" or service in RESERVATION_WORDS else "appointment"
        party = party if kind == "reservation" else None
        return {
            **fields,
            "purpose": "book",
            "kind": kind,
            "party_size": party,
            "service": params.get("service") or ("table" if kind == "reservation" else "appointment"),
            "notes": params.get("notes"),
            "repeat_every_weeks": _int(params.get("repeat_every_weeks")),
            "series_id": params.get("series_id"),
        }

    # Reschedule / cancel act on a booking Jarvis made earlier.
    booking = await bookings.find_booking(user_id, params.get("booking_id"), params.get("query") or params.get("service"))
    if booking is None:
        what = params.get("query") or params.get("service") or "that"
        return {"status": "error", "message": f"I couldn't find an upcoming booking matching “{what}”"}
    fields = {
        **common,
        "booking_id": str(booking.id),
        "business_name": booking.business_name,
        "business_phone": booking.business_phone,
        "address": booking.address,
        "service": booking.service,
        "kind": booking.kind,
        "party_size": booking.party_size,
        "original_date": booking.date,
        "original_time": booking.time,
        "calendar_event_id": booking.calendar_event_id,
        "alternatives": [],
    }
    if tool == "cancel_booking":
        return {**fields, "purpose": "cancel", "date": booking.date, "time": booking.time}
    return {**fields, "purpose": "reschedule",
            "date": params.get("date") or booking.date,
            "time": friendly_time(params.get("time") or params.get("time_range")) or booking.time}


def describe(call: dict) -> str:
    """One sentence for the approval card."""
    business, day = call["business_name"], spoken_day(call.get("date"))
    purpose = call["purpose"]
    if purpose == "hold":
        about = f" about “{call['reason']}”" if call.get("reason") else ""
        return (f"Call {business}{about}, get through their phone menu and wait on hold (up to "
                f"{settings.MAX_HOLD_MINUTES} min), then call you at {call['user_phone']} when a person answers")
    if purpose == "bills":
        verify = (f", and call you at {call['user_phone']} to connect you if they need to verify the account"
                  if call.get("user_phone") else "")
        return (f"Call {business} about your {call['service']} bill, ask what offers they have to keep you and "
                f"report back. Jarvis won't accept anything{verify}")
    if purpose == "inquire":
        return f"Call {business} and ask: “{call['question']}”"
    if purpose == "quote":
        names = [business] + [q["name"] for q in call.get("quote_queue", [])]
        listed = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
        return f"Call {listed} one after another and ask: “{call['question']}”"
    if purpose == "stock":
        names = [business] + [q["name"] for q in call.get("quote_queue", [])]
        listed = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
        return f"Call {listed} one after another to check if they have {call['item']} in stock"
    if purpose == "cancel":
        return f"Call {business} to cancel your {call['service']} on {spoken_day(call['original_date'])} at {call['original_time']}"
    if purpose == "reschedule":
        return (f"Call {business} to move your {call['service']} from {spoken_day(call['original_date'])} "
                f"to {day}, {call['time']}")
    if call.get("kind") == "reservation":
        return f"Call {business} to reserve a table for {call.get('party_size') or 2} on {day}, {call['time']}"
    return f"Call {business} to book {article(call['service'])} on {day}, {call['time']}"


async def preview(tool: str, params: dict) -> dict:
    """What the call would do, shown to the user before it is placed."""
    call = await prepare(tool, params)
    if "purpose" not in call:
        return call
    to_number, reason = _destination(call.get("business_phone"))
    if not to_number:
        return {"status": "skipped", "business": call["business_name"], "message": reason}
    names = [a.get("name") for a in call.get("alternatives", []) if a.get("name")]
    # The executor passes the user's regular when it is the place being called.
    regular = call["purpose"] == "book" and (params.get("regular") or {}).get("business_name") == call["business_name"]
    message = describe(call)
    if regular:
        message = message.replace(f"Call {call['business_name']}", f"Call your regular, {call['business_name']},", 1)
    return {
        "status": "awaiting_approval",
        "business": call["business_name"],
        "address": call.get("address"),
        "dialing": reason,
        "alternatives": names[: settings.MAX_CALL_ATTEMPTS - 1],
        "regular": regular,
        "message": message,
        # Booking and moving calls have a day and time the user can change before approving.
        "editable": call["purpose"] in ("book", "reschedule"),
        "date": call.get("date"),
        "time": call.get("time"),
    }


# ── Placing a call ────────────────────────────────────────────────────────────

def calling_hours() -> tuple[time, time] | None:
    """The BUSINESS_CALL_HOURS window, or None when calls are allowed any time."""
    start, sep, end = settings.BUSINESS_CALL_HOURS.partition("-")
    try:
        return (time.fromisoformat(start.strip()), time.fromisoformat(end.strip())) if sep else None
    except ValueError:
        logger.warning("Ignoring BUSINESS_CALL_HOURS=%r, expected HH:MM-HH:MM", settings.BUSINESS_CALL_HOURS)
        return None


def outside_calling_hours() -> str | None:
    """Why a business can't be called right now, or None when it can."""
    hours = calling_hours()
    if hours is None or settings.TEST_BUSINESS_PHONE:
        return None
    start, end = hours
    current = now().time()
    if start <= current < end:
        return None
    span = f"{friendly_time(start.strftime('%H:%M'))} and {friendly_time(end.strftime('%H:%M'))}"
    return f"Jarvis only calls businesses between {span}, ask again then"


def next_calling_time() -> datetime:
    """When calling hours next start (today if it's still early, else tomorrow)."""
    start, _ = calling_hours() or (time(8), time(21))
    current = now()
    opening = current.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
    return opening if current < opening else opening + timedelta(days=1)


async def place_call(**fields) -> dict:
    business = fields["business_name"]
    to_number, reason = _destination(fields.get("business_phone"))
    if not to_number:
        return {"status": "skipped", "business": business, "message": reason}
    if late := outside_calling_hours():
        return {"status": "skipped", "business": business, "message": late}
    public_url = await get_public_url()
    if not public_url:
        return {"status": "error", "business": business,
                "message": "No public URL for Twilio webhooks, set PUBLIC_URL or run ngrok"}
    # The day is part of the key, so the count starts over at local midnight.
    within, _ = await ratelimit.allow(
        "calls", f"{fields.get('user_id') or 'anonymous'}:{now().date().isoformat()}",
        settings.MAX_CALLS_PER_DAY, 2 * 24 * 3600,
    )
    if not within:
        return {"status": "skipped", "business": business,
                "message": f"Daily limit of {settings.MAX_CALLS_PER_DAY} calls reached, Jarvis will call again tomorrow"}

    call = await voice_calls.create_call(**fields, to_number=to_number,
                                         client_name=await _client_name(fields.get("user_id")),
                                         voice=await voices.voice_for(fields.get("user_id")))
    cid = call["call_id"]

    from twilio.rest import Client

    # Hard stop for long calls: hold time plus time to talk once connected.
    extra = ({"time_limit": (settings.MAX_HOLD_MINUTES + settings.MAX_CONNECTED_MINUTES) * 60}
             if fields["purpose"] in HOLD_PURPOSES else {})

    def dial():
        return Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN).calls.create(
            **extra,
            to=to_number,
            from_=settings.TWILIO_PHONE_NUMBER,
            url=f"{public_url}/voice/outbound?cid={cid}",
            method="POST",
            status_callback=f"{public_url}/voice/status-callback?cid={cid}",
            status_callback_event=["initiated", "ringing", "answered", "completed"],
            status_callback_method="POST",
        )

    try:
        twilio_call = await asyncio.to_thread(dial)
    except Exception as exc:
        logger.error("Twilio call failed: %s", exc)
        await voice_calls.update_call(cid, status="failed")
        return {"status": "error", "business": business, "message": f"Could not place the call: {exc}"}

    await voice_calls.update_call(cid, call_sid=twilio_call.sid, status="calling")
    logger.info("Calling %s (%s), call %s", business, fields["purpose"], cid)
    return {"status": "calling", "call_id": cid, "business": business,
            "message": f"Calling {business} now, follow along in Calls"}


async def _simulate(call: dict) -> dict:
    business, purpose = call["business_name"], call["purpose"]
    base = {"simulated": True, "business": business}
    if purpose == "bills":
        offer = {"price": "$55/month", "term": "12 months", "conditions": "simulated"}
        return {**base, "status": "offered", "offers": [offer],
                "message": f"Simulated: {business} will drop it to $55/month for 12 months. "
                           "Set Twilio keys to really call"}
    if purpose == "hold":
        return {**base, "status": "connected",
                "message": f"Simulated: Jarvis would wait on hold with {business} and call you at "
                           f"{call['user_phone']} when a person answers, set Twilio keys to really call"}
    if purpose == "quote":
        names = [business] + [q["name"] for q in call.get("quote_queue", [])]
        quotes = [{"business": n, "price": f"${55 + 10 * i}", "earliest": "tomorrow morning", "status": "quoted",
                   "answer": "(simulated quote)"} for i, n in enumerate(names)]
        return {**base, "status": "quoted", "quotes": quotes,
                "message": f"Simulated quotes from {len(quotes)} places, set Twilio keys to really call"}
    if purpose == "stock":
        names = [business] + [q["name"] for q in call.get("quote_queue", [])]
        samples = [
            {"status": "checked", "in_stock": True, "price": "$499", "can_hold": True,
             "notes": "(simulated) Two left, they can hold one until closing"},
            {"status": "checked", "in_stock": False, "price": None, "can_hold": None,
             "notes": "(simulated) Sold out, more expected next week"},
            {"status": "no_answer", "in_stock": None, "price": None, "can_hold": None,
             "notes": "(simulated) Didn't answer"},
        ]
        from app.services.call_flow import sort_stores
        stores = sort_stores([{"business": n, **samples[i % len(samples)]} for i, n in enumerate(names)])
        return {**base, "status": "checked", "item": call["item"], "stores": stores,
                "message": f"Simulated stock check of {len(stores)} stores, set Twilio keys to really call"}
    if purpose == "inquire":
        return {**base, "status": "answered", "answer": "(simulated) Yes, they can help with that.",
                "message": f"Simulated call, set Twilio keys to really ask {business}"}
    if purpose == "cancel":
        await bookings.update_booking(call["booking_id"], status="cancelled")
        return {**base, "status": "cancelled", "message": f"Simulated cancellation with {business}"}
    if purpose == "reschedule":
        await bookings.update_booking(call["booking_id"], date=call["date"], time=call["time"])
        return {**base, "status": "booked", "booked_time": call["time"], "date": call["date"],
                "message": f"Simulated reschedule with {business}"}
    return {**base, "status": "booked", "booked_time": call["time"], "date": call["date"],
            "message": f"Simulated: {describe(call)}, set Twilio keys for real calls"}


async def _run(tool: str, params: dict) -> dict:
    call = await prepare(tool, params)
    if "purpose" not in call:
        return call
    if not settings.twilio_configured:
        return await _simulate(call)
    return await place_call(**call)


async def call_business(params: dict) -> dict:
    return await _run("call_business", params)


async def get_quotes(params: dict) -> dict:
    return await _run("get_quotes", params)


async def check_stock(params: dict) -> dict:
    return await _run("check_stock", params)


async def ask_business(params: dict) -> dict:
    return await _run("ask_business", params)


async def reschedule_booking(params: dict) -> dict:
    return await _run("reschedule_booking", params)


async def cancel_booking(params: dict) -> dict:
    return await _run("cancel_booking", params)


async def hold_for_me(params: dict) -> dict:
    return await _run("hold_for_me", params)


async def lower_my_bill(params: dict) -> dict:
    return await _run("lower_my_bill", params)
