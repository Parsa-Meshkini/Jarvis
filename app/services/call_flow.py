"""What Jarvis says on a call, how it answers, and what happens when the call ends.

A call has a purpose:
  book        — book an appointment or reserve a table
  reschedule  — move an existing booking
  cancel      — cancel an existing booking
  inquire     — ask one question and report the answer

Replies to businesses are deterministic wherever possible (an LLM only classifies
what the business said), so Jarvis never invents names, numbers or times.
"""
import json
import logging

from app.agents.memory import build_user_context
from app.agents.prompts import BOOKING_EXTRACTOR_PROMPT, CALL_SUMMARY_PROMPT, INQUIRY_PROMPT
from app.core.config import settings
from app.services import bookings, voice_calls
from app.services.llm_service import LLMError, complete_chat, complete_json
from app.services.task_runner import finish_call, note_call_progress
from app.tools.calendar_tool import add_to_calendar, check_calendar, delete_event, move_event
from app.tools.timeparse import DAY_PARTS, find_offered_time, parse_date, parse_time, time_window

logger = logging.getLogger(__name__)

GOODBYE = "Perfect, thank you so much. Have a great day — goodbye!"
# Fields that carry over when Jarvis moves on to the next business.
CARRY_OVER = ("user_id", "task_id", "step_position", "purpose", "kind", "party_size", "service", "notes",
              "date", "time", "repeat_every_weeks", "series_id")
RETRYABLE = {"unavailable", "no-answer", "busy", "failed", "ended"}


# ── Wording ───────────────────────────────────────────────────────────────────

def spoken_date(value: str | None) -> str:
    try:
        day = parse_date(value)
    except ValueError:
        return value or "tomorrow"
    return day.strftime("%A, %B ") + str(day.day)


def spoken_clock(value) -> str:
    """time(17, 0) → '5pm', time(14, 30) → '2:30pm'."""
    hour = value.hour % 12 or 12
    minutes = f":{value.minute:02d}" if value.minute else ""
    return f"{hour}{minutes}{'am' if value.hour < 12 else 'pm'}"


def _when(time_text: str | None) -> str:
    text = (time_text or "afternoon").strip()
    return f"in the {text}" if text.lower() in DAY_PARTS else f"around {text}"


def fits_window(offered: str, wanted: str) -> bool:
    """Whether an offered time (e.g. '6pm') falls inside the window the user asked for."""
    if not wanted:
        return True
    start, end = time_window(wanted)
    return start <= parse_time(offered) <= end


def opening(call: dict) -> str:
    who = f"my client {call['client_name']}" if call.get("client_name") else "a client"
    hello = f"Hi, this is Jarvis, an AI assistant calling on behalf of {who}."
    day = spoken_date(call.get("date"))
    purpose = call.get("purpose", "book")
    if purpose == "inquire":
        return f"{hello} I have a quick question: {call['question']}"
    if purpose == "cancel":
        return (f"{hello} I'm calling to cancel a {call['service']} booked for "
                f"{spoken_date(call.get('original_date'))} at {call.get('original_time')}.")
    if purpose == "reschedule":
        return (f"{hello} There's a {call['service']} booked for {spoken_date(call.get('original_date'))} "
                f"at {call.get('original_time')} that we need to move. Do you have anything on {day}, "
                f"{_when(call.get('time'))}?")
    if call.get("kind") == "reservation":
        notes = f" {call['notes'].rstrip('.')}." if call.get("notes") else ""
        return (f"{hello} I'd like to reserve a table for {call.get('party_size') or 2} on {day}, "
                f"{_when(call.get('time'))}.{notes} Do you have anything available?")
    return f"{hello} I'd like to book a {call['service']} for {day}, {_when(call.get('time'))}. Do you have anything available?"


# ── Replies ───────────────────────────────────────────────────────────────────

async def _classify(utterance: str, call: dict) -> dict:
    context = {
        "we_want": {k: call.get(k) for k in ("purpose", "service", "date", "time", "party_size")},
        "recent_transcript": [{"role": t["role"], "content": t["content"]} for t in call.get("transcript", [])[-6:]],
        "business_just_said": utterance,
    }
    try:
        return await complete_json(BOOKING_EXTRACTOR_PROMPT, json.dumps(context), max_tokens=200, temperature=0)
    except LLMError as exc:
        logger.error("Booking extractor failed: %s", exc)
        return {"asked_for": "other", "update_state": {}}


def _details_reply(asked: str, call: dict, phone: str) -> str | None:
    name = call.get("client_name") or ""
    if asked == "client_name":
        return f"It's for {name}." if name else "Please put it under Jarvis — my client will confirm on arrival."
    if asked == "phone":
        return f"The number is {phone}." if phone else "You can reach us at the number I'm calling from."
    if asked == "client_details":
        return " ".join([f"It's for {name}." if name else "Please put it under Jarvis.",
                         f"The number is {phone}." if phone else "You can reach us at the number I'm calling from."])
    return None


def booking_reply(signal: dict, call: dict, utterance: str, phone: str = "") -> tuple[str, dict, str | None]:
    """Reply when booking or rescheduling. Returns (what to say, fields to save, final status or None)."""
    asked = signal.get("asked_for") or "other"
    updates = {k: v for k, v in (signal.get("update_state") or {}).items() if v}
    booked = call.get("booked_time")
    date_text = spoken_date(call.get("date"))
    patch: dict = {}

    if (details := _details_reply(asked, call, phone)) is not None:
        return details, patch, None
    if asked == "service":
        what = (f"a table for {call.get('party_size') or 2}" if call.get("kind") == "reservation"
                else f"a {call.get('service') or 'standard appointment'}")
        return f"It's for {what}.", patch, None
    if asked in ("date", "time"):
        return f"{date_text}, ideally {_when(call.get('time'))}.", patch, None

    if asked == "availability":
        offered = find_offered_time(updates.get("business_offered_times") or "") or find_offered_time(utterance)
        if not offered:
            return "That sounds good — what time would that be?", patch, None
        wanted = call.get("time") or ""
        if not fits_window(offered, wanted) and not call.get("asked_for_window"):
            # Ask once for the time the user wanted before settling for something else.
            start, end = time_window(wanted)
            patch["asked_for_window"] = True
            return (f"Hmm, {offered} is a little outside what my client asked for. "
                    f"Is there anything between {spoken_clock(start)} and {spoken_clock(end)}?"), patch, None
        patch["booked_time"] = offered
        patch["outside_window"] = not fits_window(offered, wanted)
        who = f" for {call['client_name']}" if call.get("client_name") else ""
        return f"{offered} works. Please book that{who}.", patch, None

    if asked == "confirm":
        if booked:
            return GOODBYE, patch, "booked"
        if offered := find_offered_time(utterance):
            patch["booked_time"] = offered
            patch["outside_window"] = not fits_window(offered, call.get("time") or "")
            return GOODBYE, patch, "booked"
        return "Great — what time is that booked for?", patch, None

    if asked == "unavailable":
        return "No problem, thanks for checking. Have a good day — goodbye!", patch, "unavailable"

    if booked:
        return f"Just to confirm — that's {booked} on {date_text}?", patch, None
    return f"Do you have anything on {date_text}, {_when(call.get('time'))}?", patch, None


def cancel_reply(signal: dict, call: dict, phone: str = "") -> tuple[str, dict, str | None]:
    asked = signal.get("asked_for") or "other"
    if (details := _details_reply(asked, call, phone)) is not None:
        return details, {}, None
    if asked == "confirm":
        return "Thank you, that's all I needed. Have a great day — goodbye!", {}, "cancelled"
    return (f"I'd just like to cancel the {call.get('service')} on {spoken_date(call.get('original_date'))} "
            f"at {call.get('original_time')}, please."), {}, None


async def inquiry_reply(call: dict) -> tuple[str, dict, str | None]:
    context = {"question": call["question"],
               "transcript": [{"role": t["role"], "content": t["content"]} for t in call.get("transcript", [])[-8:]]}
    try:
        verdict = await complete_json(INQUIRY_PROMPT, json.dumps(context), max_tokens=150, temperature=0)
    except LLMError:
        verdict = {}
    if verdict.get("answered") and verdict.get("answer"):
        return ("That's great, thank you so much. That's all I needed — goodbye!",
                {"answer": verdict["answer"]}, "answered")
    if verdict.get("they_asked"):
        name = call.get("client_name")
        return (f"It's just a quick question for {'my client ' + name if name else 'my client'} — {call['question']}",
                {}, None)
    return f"Sorry, just to check — {call['question']}", {}, None


async def respond(call: dict, heard: str) -> tuple[str, dict, str | None]:
    """Jarvis's next line, given what the business just said (already in the transcript)."""
    purpose = call.get("purpose", "book")
    if purpose == "inquire":
        return await inquiry_reply(call)
    phone = (await build_user_context(call.get("user_id"))).get("phone", "")
    signal = await _classify(heard, call)
    if purpose == "cancel":
        return cancel_reply(signal, call, phone)
    return booking_reply(signal, call, heard, phone)


# ── After the call ────────────────────────────────────────────────────────────

async def _summarise(call: dict) -> None:
    transcript = call.get("transcript") or []
    if len(transcript) < 2:
        return
    text = "\n".join(f"{'Jarvis' if t['role'] == 'assistant' else 'Business'}: {t['content']}" for t in transcript)
    try:
        summary = await complete_chat([{"role": "system", "content": CALL_SUMMARY_PROMPT},
                                       {"role": "user", "content": text}], max_tokens=120, temperature=0.2)
    except LLMError:
        return
    await voice_calls.update_call(call["call_id"], summary=summary)


async def _try_next_business(call: dict, reason: str) -> bool:
    from app.tools.calling import place_call

    alternatives = call.get("alternatives") or []
    attempt = call.get("attempt") or 1
    if call.get("purpose") != "book" or not alternatives or attempt >= settings.MAX_CALL_ATTEMPTS:
        return False
    nxt, rest = alternatives[0], alternatives[1:]
    result = await place_call(
        **{k: call.get(k) for k in CARRY_OVER},
        business_name=nxt.get("name"), business_phone=nxt.get("phone_number"), address=nxt.get("address"),
        alternatives=rest, attempt=attempt + 1,
    )
    if result.get("status") != "calling":
        return False
    await note_call_progress(call.get("task_id"), call.get("step_position"), status="calling",
                             call_id=result["call_id"], business=nxt.get("name"),
                             message=f"{reason} — now calling {nxt.get('name')}")
    return True


async def _booked(call: dict) -> None:
    purpose, user_id = call.get("purpose"), call.get("user_id")
    if purpose == "reschedule":
        if call.get("calendar_event_id"):
            await move_event(user_id, call["calendar_event_id"], call["date"], call["booked_time"])
        await bookings.update_booking(call["booking_id"], date=bookings._iso(call["date"]), time=call["booked_time"])
        await finish_call(call.get("task_id"), call.get("step_position"), outcome={
            "status": "booked", "booked_time": call["booked_time"],
            "message": f"Moved your {call['service']} to {spoken_date(call['date'])} at {call['booked_time']}"})
        return

    message = f"Booked with {call['business_name']} at {call['booked_time']}"
    if call.get("outside_window"):
        message += f" (outside your preferred {call.get('time')})"
        # Only the requested window was checked before the call.
        free = await check_calendar({"user_id": user_id, "date": call.get("date"), "time_range": call["booked_time"]})
        if free.get("available") is False:
            message += " — this clashes with something on your calendar"
    title = (f"Table for {call.get('party_size') or 2}" if call.get("kind") == "reservation"
             else (call.get("service") or "Appointment").capitalize())
    calendar = await add_to_calendar({
        "user_id": user_id, "title": title, "business_name": call.get("business_name"),
        "address": call.get("address"), "date": call.get("date"), "booked_time": call["booked_time"],
        "duration_minutes": 90 if call.get("kind") == "reservation" else 60,
    })
    booking = await bookings.record_booking(call, calendar.get("event_id"))
    await finish_call(call.get("task_id"), call.get("step_position"), outcome={
        "status": "booked", "booked_time": call["booked_time"], "business": call["business_name"],
        "booking_id": str(booking.id) if booking else None, "message": message,
    }, calendar_output=calendar)


async def finish(call: dict, final_status: str) -> None:
    """Everything that happens once a call is over. Runs in the background."""
    call = await voice_calls.get_call(call["call_id"]) or call
    if call.get("finished"):
        return
    await voice_calls.update_call(call["call_id"], finished=True)
    await _summarise(call)
    purpose = call.get("purpose", "book")
    try:
        if final_status == "booked":
            await _booked(call)
            return
        if final_status == "cancelled":
            if call.get("calendar_event_id"):
                await delete_event(call.get("user_id"), call["calendar_event_id"])
            await bookings.update_booking(call["booking_id"], status="cancelled")
            await finish_call(call.get("task_id"), call.get("step_position"), outcome={
                "status": "cancelled", "message": f"Cancelled with {call['business_name']}"})
            return
        if final_status == "answered":
            await finish_call(call.get("task_id"), call.get("step_position"), outcome={
                "status": "answered", "answer": call.get("answer"),
                "message": f"{call['business_name']}: “{call.get('answer')}”"})
            return

        spoke = len(call.get("transcript") or []) > 0
        if not spoke and final_status == "ended":
            reason = ("The call ended before Jarvis could speak — on a Twilio trial account, "
                      "press any key after the trial message")
        else:
            reason = {"unavailable": f"{call['business_name']} had no availability",
                      "no-answer": f"{call['business_name']} didn't answer",
                      "busy": f"{call['business_name']}'s line was busy"}.get(
                final_status, f"The call with {call['business_name']} ended without a result")
            if final_status in RETRYABLE and await _try_next_business(call, reason):
                return
        await finish_call(call.get("task_id"), call.get("step_position"),
                          outcome={"status": "not_booked" if purpose != "inquire" else "failed", "message": reason})
    except Exception:
        logger.exception("Finishing call %s failed", call["call_id"])
