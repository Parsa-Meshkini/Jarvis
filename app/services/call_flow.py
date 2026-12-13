"""What Jarvis says on a call, how it answers, and what happens when the call ends.

A call has a purpose:
  book, book an appointment or reserve a table
  reschedule, move an existing booking
  cancel, cancel an existing booking
  inquire, ask one question and report the answer
  quote, ask several places for a price, one after another
  stock, ask several stores whether they have an item in stock, one after another

The model writes each reply from the whole conversation so Jarvis sounds like a person
and can recover when it's misunderstood; it only gets the facts below, and the rules
that matter (time window, never booking without a time, outcomes) are enforced in code.
"""
import asyncio
import json
import logging
import re

from app.agents.memory import build_user_context
from app.agents.prompts import CALL_PROMPT, CALL_SUMMARY_PROMPT
from app.core.config import settings
from app.services import bookings, voice_calls
from app.services.llm_service import LLMError, complete_chat, complete_json
from app.services.task_runner import finish_call, note_call_progress
from app.tools.calendar_tool import add_to_calendar, check_calendar, delete_event, move_event
from app.tools.timeparse import DAY_PARTS, find_offered_time, friendly_time, now, parse_date, parse_time, time_window

logger = logging.getLogger(__name__)

# Fields that carry over when Jarvis moves on to the next business.
CARRY_OVER = ("user_id", "task_id", "step_position", "purpose", "kind", "party_size", "service", "notes",
              "date", "time", "repeat_every_weeks", "series_id", "time_changed")
RETRYABLE = {"unavailable", "no-answer", "busy", "failed", "ended"}
CONFIRM_WORDS = re.compile(r"\b(booked|all set|confirmed|you're in|youre in|got you|put you down|see you)\b", re.IGNORECASE)


# ── Wording ───────────────────────────────────────────────────────────────────

def spoken_date(value: str | None) -> str:
    try:
        day = parse_date(value)
    except ValueError:
        return value or "tomorrow"
    delta = (day - now().date()).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    return day.strftime("%A, %B ") + str(day.day)


def spoken_clock(value) -> str:
    """time(17, 0) → '5pm', time(14, 30) → '2:30pm'."""
    hour = value.hour % 12 or 12
    minutes = f":{value.minute:02d}" if value.minute else ""
    return f"{hour}{minutes}{'am' if value.hour < 12 else 'pm'}"


def _when(time_text: str | None) -> str:
    text = (time_text or "afternoon").strip()
    return f"in the {text}" if text.lower() in DAY_PARTS else f"around {text}"


def _window_text(wanted: str) -> str:
    start, end = time_window(wanted)
    return f"{spoken_clock(start)} to {spoken_clock(end)}"


def fits_window(offered: str, wanted: str) -> bool:
    """Whether an offered time (e.g. '6pm') falls inside the window the user asked for."""
    if not wanted:
        return True
    start, end = time_window(wanted)
    return start <= parse_time(offered) <= end


def _what(call: dict) -> str:
    if call.get("kind") == "reservation":
        return f"a table for {call.get('party_size') or 2}"
    from app.tools.calling import article
    return article(call.get("service") or "appointment")


def opening(call: dict) -> str:
    client = _name(call.get("client_name"))
    hello = f"Hi there! I'm Jarvis, an AI assistant calling for my client{', ' + client if client else ''}."
    day = spoken_date(call.get("date"))
    purpose = call.get("purpose", "book")
    if purpose in ("inquire", "quote", "stock"):
        question = call["question"].strip()
        if question[:1].isupper() and not question.startswith(("I ", "I'")):
            question = question[0].lower() + question[1:]
        return f"{hello} I just had a quick question, {question}"
    if purpose == "cancel":
        return (f"{hello} I'm calling to cancel {_what(call)} that's booked for "
                f"{spoken_date(call.get('original_date'))} at {call.get('original_time')}.")
    if purpose == "reschedule":
        return (f"{hello} There's {_what(call)} booked for {spoken_date(call.get('original_date'))} at "
                f"{call.get('original_time')}, and we'd like to move it. Do you have anything {day}, {_when(call.get('time'))}?")
    notes = f" {call['notes'].rstrip('.')}." if call.get("notes") else ""
    verb = "reserve" if call.get("kind") == "reservation" else "book"
    return f"{hello} I was hoping to {verb} {_what(call)} {day}, {_when(call.get('time'))}.{notes} Do you have anything open?"


# ── The conversation ──────────────────────────────────────────────────────────

GOALS = {
    "book": "Book {what} on {day}, {when}.",
    "reschedule": "Move the existing {what} from {original} to {day}, {when}.",
    "cancel": "Cancel the existing {what} booked for {original}.",
    "inquire": "Ask: {question}",
    "quote": "Get a quote, ask: {question}",
    "stock": "Check stock, ask: {question} If they have it, also get the price and whether they could hold one for pickup.",
}


def _facts(call: dict, phone: str) -> dict:
    wanted = call.get("time") or ""
    goal = GOALS.get(call.get("purpose", "book"), GOALS["book"]).format(
        what=_what(call), day=spoken_date(call.get("date")), when=_when(wanted),
        original=f"{spoken_date(call.get('original_date'))} at {call.get('original_time')}",
        question=call.get("question", ""),
    )
    facts = {
        "purpose": call.get("purpose", "book"),
        "goal": goal,
        "business": call.get("business_name"),
        "client_name": _name(call.get("client_name")) or None,
        "client_phone": phone or None,
        "today": now().strftime("%A, %B ") + str(now().day),
        "date": spoken_date(call.get("date")) if call.get("date") else None,
        "price_so_far": call.get("price"),
        "earliest_so_far": call.get("earliest"),
        "item": call.get("item"),
        "in_stock_so_far": call.get("in_stock"),
        "can_hold_so_far": call.get("can_hold"),
        "preferred_window": _window_text(wanted) if wanted else "any time",
        "notes": call.get("notes"),
        "question": call.get("question"),
        "time_already_agreed": call.get("booked_time"),
        "times_they_offered": call.get("offered_times") or None,
        "already_asked_for_preferred_window": bool(call.get("asked_for_window")),
    }
    return {k: v for k, v in facts.items() if v not in (None, "")}


def yes_no(value) -> bool | None:
    """The model's yes / no answer (true, "yes", "no", null...) as True, False, or None when unknown."""
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in ("yes", "y", "true", "in stock"):
        return True
    if text in ("no", "n", "false", "out of stock", "sold out"):
        return False
    return None


def _name(text: str | None) -> str:
    """'PARSA' / 'parsa' → 'Parsa' (memory keeps whatever was typed)."""
    text = (text or "").strip()
    return text.title() if text.isupper() or text.islower() else text


def _closest(offered: list[str], wanted: str) -> str:
    """The offered time nearest the middle of the window the user wanted."""
    start, end = time_window(wanted)
    middle = (start.hour * 60 + start.minute + end.hour * 60 + end.minute) / 2
    return min(offered, key=lambda t: abs(parse_time(t).hour * 60 + parse_time(t).minute - middle))


GOODBYE_RE = re.compile(r"\b(good ?bye|bye|have a (great|good|nice|lovely) (day|one|night|evening|weekend)|"
                        r"that's (it|all)|that is (it|all))\b", re.IGNORECASE)


def _sounds_like_goodbye(text: str) -> bool:
    return bool(GOODBYE_RE.search(text or ""))


def _clean(text: str) -> str:
    return " ".join((text or "").replace("*", "").replace("#", "").split())


async def respond(call: dict, heard: str) -> tuple[str, dict, str | None]:
    """Jarvis's next line, given what the business just said (already in the transcript).

    Returns (what to say, fields to save on the call, final status if the call should end).
    The wording comes from the model; the rules that matter are enforced here.
    """
    phone = (await build_user_context(call.get("user_id"))).get("phone", "")
    payload = {
        "FACTS": _facts(call, phone),
        "transcript": [{"speaker": "Jarvis" if t["role"] == "assistant" else "Business", "said": t["content"]}
                       for t in call.get("transcript", [])[-14:]],
        "business_just_said": heard,
    }
    try:
        out = await complete_json(CALL_PROMPT, json.dumps(payload), max_tokens=250, temperature=0.4)
    except LLMError as exc:
        logger.error("Call reply failed: %s", exc)
        return "Sorry, I didn't quite catch that, could you say it again?", {}, None

    reply = _clean(out.get("reply")) or "Sorry, could you say that again?"
    outcome = out.get("outcome") or "continue"
    purpose = call.get("purpose", "book")
    patch: dict = {}
    if out.get("asked_for_preferred_window"):
        patch["asked_for_window"] = True
    offered = call.get("offered_times") or []
    if (heard_time := find_offered_time(heard)) and heard_time not in offered:
        offered = [*offered, heard_time]
        patch["offered_times"] = offered

    if purpose == "stock":
        return _stock_turn(call, heard, out, reply, outcome, patch)
    if outcome == "unavailable" and purpose in ("book", "reschedule") and offered and not call.get("booked_time"):
        # The model gave up while the business had actually offered a time: take the closest one.
        best = _closest(offered, call.get("time") or "")
        return (f"No problem, {best} works, then. Could you put us down for {best}?"), \
            {**patch, "booked_time": best, "outside_window": not fits_window(best, call.get("time") or ""),
             "asked_for_window": True}, None
    if outcome in ("unavailable", "wrong_business"):
        return reply, patch, "unavailable"

    if purpose in ("book", "reschedule"):
        raw = str(out.get("booked_time") or "")
        offered = find_offered_time(raw) or (friendly_time(raw) if re.fullmatch(r"\d{1,2}:\d{2}", raw.strip()) else None)
        wanted = call.get("time") or ""
        if offered and offered != call.get("booked_time"):
            if not fits_window(offered, wanted) and not (call.get("asked_for_window") or patch.get("asked_for_window")):
                # Ask once for the window the user wanted before settling for something else.
                who = _name(call.get("client_name")) or "my client"
                return (f"Hmm, {offered} is a little outside what {who} was hoping for, "
                        f"is there anything between {_window_text(wanted)}?"), {**patch, "asked_for_window": True}, None
            patch.update(booked_time=offered, outside_window=not fits_window(offered, wanted))
        if outcome != "booked" and (_sounds_like_goodbye(heard) or _sounds_like_goodbye(reply)):
            if patch.get("booked_time") or call.get("booked_time"):
                return reply if _sounds_like_goodbye(reply) else "Perfect, thanks so much, bye!", patch, "booked"
            return reply if _sounds_like_goodbye(reply) else "Thanks anyway, bye!", patch, "ended"
        if outcome == "booked":
            if not (patch.get("booked_time") or call.get("booked_time")):
                return "Great, just so I have it right, what time is that for?", patch, None
            # The model tends to call it booked the moment Jarvis accepts a time. Only end the
            # call once the business has confirmed: either a time agreed on an earlier turn, or
            # their own words confirm a time ("you're booked for 6:30").
            confirmed_now = CONFIRM_WORDS.search(heard) and find_offered_time(heard) or call.get("booked_time")
            if not confirmed_now:
                return reply, patch, None
            return reply, patch, "booked"
        return reply, patch, None

    if purpose == "cancel" and outcome == "cancelled":
        return reply, patch, "cancelled"
    if purpose in ("inquire", "quote"):
        # Keep what we've learned as soon as we hear it, so nothing is lost if the call ends abruptly.
        for key in ("answer", "price", "earliest"):
            if value := _clean(out.get(key) or ""):
                patch[key] = value
        price = patch.get("price") or call.get("price")
        earliest = patch.get("earliest") or call.get("earliest")
        if purpose == "quote" and price and earliest and not (patch.get("answer") or call.get("answer")):
            patch["answer"] = f"{price}, earliest {earliest}"
        known = patch.get("answer") or call.get("answer")
        if outcome == "answered" and known:
            return reply, patch, "answered"
        if purpose == "quote" and price and earliest:
            # Got what we came for, wrap up instead of drifting into booking.
            ending = reply if _sounds_like_goodbye(reply) else "Perfect, that's everything I needed, thanks so much! Bye."
            return ending, patch, "answered"
        if _sounds_like_goodbye(heard) or _sounds_like_goodbye(reply):
            ending = reply if _sounds_like_goodbye(reply) else "Thanks so much, bye!"
            return ending, patch, "answered" if known else "ended"
        return reply, patch, None

    if _sounds_like_goodbye(heard) or _sounds_like_goodbye(reply):
        # Someone said goodbye: end the call instead of asking another question.
        ending = reply if _sounds_like_goodbye(reply) else "Thanks so much, bye!"
        if purpose in ("book", "reschedule") and (patch.get("booked_time") or call.get("booked_time")):
            return ending, patch, "booked"
        return ending, patch, "ended"
    return reply, patch, None


def _stock_turn(call: dict, heard: str, out: dict, reply: str, outcome: str, patch: dict):
    """A turn of a stock check: get yes / no, then the price and whether they'd hold one, then hang up."""
    # Keep what we've learned as soon as we hear it, so nothing is lost if the call ends abruptly.
    for key in ("answer", "price"):
        if value := _clean(out.get(key) or ""):
            patch[key] = value
    for key in ("in_stock", "can_hold"):
        if (value := yes_no(out.get(key))) is not None:
            patch[key] = value
    in_stock = patch.get("in_stock", call.get("in_stock"))
    price = patch.get("price") or call.get("price")
    can_hold = patch.get("can_hold", call.get("can_hold"))
    if in_stock is False or (in_stock and price and can_hold is not None):
        # Got what we came for: hang up instead of drifting into buying or reserving.
        ending = reply if _sounds_like_goodbye(reply) else "Perfect, that's everything I needed, thanks so much! Bye."
        return ending, patch, "answered"
    if outcome in ("answered", "unavailable", "wrong_business") and in_stock is not None:
        return reply, patch, "answered"
    if outcome in ("unavailable", "wrong_business"):  # closed, or not the kind of store that sells it
        return reply, patch, "unavailable"
    if _sounds_like_goodbye(heard) or _sounds_like_goodbye(reply):
        ending = reply if _sounds_like_goodbye(reply) else "Thanks so much, bye!"
        return ending, patch, "answered" if in_stock is not None else "ended"
    return reply, patch, None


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
                             message=f"{reason}, now calling {nxt.get('name')}")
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
    if call.get("outside_window") or call.get("time_changed"):
        # The calendar was only checked for the requested window (or the day/time
        # before the user changed it on the approval card), so check the booked slot.
        free = await check_calendar({"user_id": user_id, "date": call.get("date"), "time_range": call["booked_time"]})
        if free.get("available") is False:
            message += ", this clashes with something on your calendar"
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


def price_value(price: str | None) -> float | None:
    """'$65', '$40–60', 'about 55 dollars' → the lowest number, for comparing quotes."""
    numbers = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", price or "")]
    return min(numbers) if numbers else None


def _quotes_summary(quotes: list[dict]) -> str:
    got = [q for q in quotes if q.get("status") == "quoted"]
    if not got:
        return "Nobody gave a quote"
    priced = [q for q in got if price_value(q.get("price")) is not None]
    best = min(priced, key=lambda q: price_value(q["price"])) if priced else None
    text = f"Got {len(got)} quote{'s' if len(got) != 1 else ''}"
    return f"{text}, cheapest: {best['business']} ({best['price']})" if best else text


STOCK_ORDER = {True: 0, None: 1, False: 2}


def sort_stores(stores: list[dict]) -> list[dict]:
    """Stores that have it first, then the ones we couldn't find out about, then the ones that don't."""
    return sorted(stores, key=lambda s: STOCK_ORDER.get(s.get("in_stock"), 1))


def stock_summary(stores: list[dict], item: str) -> str:
    have = [s for s in stores if s.get("in_stock") is True]
    if not have:
        if any(s.get("in_stock") is False for s in stores):
            return f"Nobody had {item} in stock"
        return f"Couldn't find out who has {item} in stock"
    named = ", ".join(f"{s['business']} ({s['price']})" if s.get("price") else s["business"] for s in have)
    return f"In stock at {len(have)} of {len(stores)} stores: {named}"


def _result_entry(call: dict, final_status: str, reason: str) -> dict:
    """This place's row in the quote or stock table."""
    entry = {"business": call["business_name"], "phone_number": call.get("business_phone"),
             "address": call.get("address")}
    if call.get("purpose") == "stock":
        if final_status == "answered":
            return {**entry, "status": "checked", "in_stock": call.get("in_stock"), "price": call.get("price"),
                    "can_hold": call.get("can_hold"), "notes": call.get("answer")}
        return {**entry, "status": "no_answer", "in_stock": None, "notes": reason}
    if final_status == "answered":
        return {**entry, "status": "quoted", "price": call.get("price"), "earliest": call.get("earliest"),
                "answer": call.get("answer")}
    return {**entry, "status": "no_quote", "answer": reason}


async def _next_quote(call: dict, final_status: str, reason: str) -> None:
    """Record this place's answer, then call the next one (or wrap up). Shared by quotes and stock checks."""
    from app.tools.calling import place_call

    stock = call.get("purpose") == "stock"
    quotes = [*(call.get("quotes") or []), _result_entry(call, final_status, reason)]
    queue = list(call.get("quote_queue") or [])

    while queue:
        nxt = queue.pop(0)
        result = await place_call(
            **{k: call.get(k) for k in ("user_id", "task_id", "step_position", "purpose", "service", "question",
                                        "item", "date", "time", "quote_total")},
            business_name=nxt["name"], business_phone=nxt.get("phone_number"), address=nxt.get("address"),
            quote_queue=queue, quotes=quotes, alternatives=[],
        )
        if result.get("status") == "calling":
            done = f"Checked {len(quotes)}" if stock else f"Got {len(quotes)}"
            await note_call_progress(call.get("task_id"), call.get("step_position"), status="calling",
                                     call_id=result["call_id"], **{"stores" if stock else "quotes": quotes},
                                     message=f"{done} of {call.get('quote_total')}, now calling {nxt['name']}")
            return
        if stock:
            quotes.append({"business": nxt["name"], "status": "no_answer", "in_stock": None,
                           "notes": result.get("message")})
        else:
            quotes.append({"business": nxt["name"], "status": "no_quote", "answer": result.get("message")})

    if stock:
        stores = sort_stores(quotes)
        outcome = {"status": "checked" if any(s["status"] == "checked" for s in stores) else "failed",
                   "item": call.get("item"), "stores": stores,
                   "message": stock_summary(stores, call.get("item") or "it")}
    else:
        outcome = {"status": "quoted" if any(q["status"] == "quoted" for q in quotes) else "failed",
                   "quotes": quotes, "message": _quotes_summary(quotes)}
    await finish_call(call.get("task_id"), call.get("step_position"), outcome=outcome)


async def finish(call: dict, final_status: str) -> None:
    """Everything that happens once a call is over. Runs in the background."""
    call = await voice_calls.get_call(call["call_id"]) or call
    if call.get("finished"):
        return
    await voice_calls.update_call(call["call_id"], finished=True)
    await _summarise(call)
    purpose = call.get("purpose", "book")
    try:
        from app.services import hold_flow
        if purpose in hold_flow.HOLD_PURPOSES:
            await hold_flow.finish(call, final_status)
            return
        if purpose == "quote" and (final_status == "answered" or call.get("price") or call.get("answer")):
            await _next_quote(call, "answered", "")
            return
        if purpose == "stock" and (final_status == "answered" or call.get("in_stock") is not None):
            await _next_quote(call, "answered", "")
            return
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
            reason = ("The call ended before Jarvis could speak, on a Twilio trial account, "
                      "press any key after the trial message")
        else:
            no_help = "couldn't help" if purpose == "stock" else "had no availability"
            reason = {"unavailable": f"{call['business_name']} {no_help}",
                      "no-answer": f"{call['business_name']} didn't answer",
                      "busy": f"{call['business_name']}'s line was busy"}.get(
                final_status, f"The call with {call['business_name']} ended without a result")
            if final_status in RETRYABLE and await _try_next_business(call, reason):
                return
        if purpose in ("quote", "stock"):  # one place not answering shouldn't stop the comparison
            await _next_quote(call, final_status, reason)
            return
        await finish_call(call.get("task_id"), call.get("step_position"),
                          outcome={"status": "not_booked" if purpose != "inquire" else "failed", "message": reason})
    except Exception:
        logger.exception("Finishing call %s failed", call["call_id"])


async def stop_call(call: dict) -> dict:
    """The user hung up from the dashboard: end the call and don't try anyone else."""
    # Mark it first, so the status callback Twilio sends for the hang-up is ignored
    # and finish() doesn't move on to the next business or quote.
    call = await voice_calls.update_call(call["call_id"], status="stopped", finished=True) or call
    sids = [sid for sid in (call.get("call_sid"), call.get("user_call_sid")) if sid]
    if sids and settings.twilio_configured:
        from twilio.rest import Client
        client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        for sid in sids:
            try:
                await asyncio.to_thread(lambda sid=sid: client.calls(sid).update(status="completed"))
            except Exception as exc:  # already over, most likely
                logger.warning("Could not hang up %s: %s", sid, exc)
    await _summarise(call)

    outcome = {"status": "stopped", "message": f"You hung up the call with {call.get('business_name') or 'the caller'}"}
    if call.get("purpose") == "stock":
        outcome["stores"] = sort_stores(call.get("quotes") or [])
    elif call.get("purpose") == "quote":
        outcome["quotes"] = call.get("quotes") or []
    await finish_call(call.get("task_id"), call.get("step_position"), outcome=outcome)
    return await voice_calls.get_call(call["call_id"]) or call
