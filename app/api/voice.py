"""Twilio voice webhooks and the dashboard's call endpoints.

Outbound booking call:  /voice/outbound → /voice/booking-respond (loop) → hang up
Inbound call:           /voice/incoming → /voice/inbound-respond (loop)
Call progress:          /voice/status-callback
"""
import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Gather, VoiceResponse

from app.agents.memory import build_user_context, find_user_by_phone
from app.agents.prompts import BOOKING_EXTRACTOR_PROMPT, INBOUND_PROMPT
from app.core.config import settings
from app.core.public_url import get_public_url
from app.services import voice_calls
from app.services.auth_service import get_current_user
from app.services.llm_service import LLMError, complete_chat, complete_json
from app.services.task_runner import finish_call
from app.tools.calendar_tool import add_to_calendar
from app.tools.calendar_tool import check_calendar
from app.tools.timeparse import find_offered_time, parse_date, parse_time, time_window

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/voice", tags=["voice"])

POLLY_VOICE = "Polly.Joanna-Neural"
MAX_SILENCES = 3
GOODBYES = ("goodbye", "bye", "hang up", "that's all", "that is all")
AUDIO_NAME = re.compile(r"^[a-f0-9]{32}\.mp3$")
TERMINAL_TWILIO = {"completed", "busy", "no-answer", "failed", "canceled"}


# ── Request verification ──────────────────────────────────────────────────────

async def twilio_form(request: Request) -> dict[str, str]:
    """Parsed webhook form, after checking it really came from Twilio."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    if not settings.VALIDATE_TWILIO_SIGNATURE:
        return form
    if not settings.TWILIO_AUTH_TOKEN:
        raise HTTPException(status_code=503, detail="Voice is not configured")

    signature = request.headers.get("X-Twilio-Signature", "")
    validator = RequestValidator(settings.TWILIO_AUTH_TOKEN)
    candidates = [str(request.url)]
    if public := await get_public_url():
        query = f"?{request.url.query}" if request.url.query else ""
        candidates.append(f"{public}{request.url.path}{query}")
    if not any(validator.validate(url, form, signature) for url in candidates):
        logger.warning("Rejected voice webhook with a bad Twilio signature: %s", request.url.path)
        raise HTTPException(status_code=403, detail="Invalid Twilio signature")
    return form


# ── Speech helpers ────────────────────────────────────────────────────────────

def _audio_dir() -> Path:
    path = Path(settings.AUDIO_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


async def _elevenlabs_url(text: str, public_url: str) -> str | None:
    if not (settings.ELEVENLABS_API_KEY and public_url):
        return None
    name = hashlib.sha256(f"{settings.ELEVENLABS_VOICE_ID}:{text}".encode()).hexdigest()[:32] + ".mp3"
    path = _audio_dir() / name
    if not path.exists():
        def synthesize() -> None:
            from elevenlabs.client import ElevenLabs

            audio = ElevenLabs(api_key=settings.ELEVENLABS_API_KEY).text_to_speech.convert(
                text=text, voice_id=settings.ELEVENLABS_VOICE_ID, model_id="eleven_flash_v2_5",
            )
            tmp = path.with_suffix(".part")
            with open(tmp, "wb") as f:
                for chunk in audio:
                    f.write(chunk)
            tmp.rename(path)

        try:
            await asyncio.to_thread(synthesize)
        except Exception as exc:
            logger.error("ElevenLabs failed, falling back to Polly: %s", exc)
            return None
    return f"{public_url}/voice/audio/{name}"


async def _say(target, text: str, public_url: str) -> None:
    if audio := await _elevenlabs_url(text, public_url):
        target.play(audio)
    else:
        target.say(text, voice=POLLY_VOICE)


async def _speak_and_listen(text: str, action: str) -> Response:
    public_url = await get_public_url()
    twiml = VoiceResponse()
    gather = Gather(
        input="speech", action=f"{public_url}{action}", method="POST",
        speech_timeout="auto", speech_model="phone_call", language="en-US",
        action_on_empty_result=True,
    )
    await _say(gather, text, public_url)
    twiml.append(gather)
    return Response(str(twiml), media_type="application/xml")


async def _speak_and_hang_up(text: str) -> Response:
    twiml = VoiceResponse()
    await _say(twiml, text, await get_public_url())
    twiml.hangup()
    return Response(str(twiml), media_type="application/xml")


def _spoken_date(value: str) -> str:
    try:
        day = parse_date(value)
    except ValueError:
        return value or "tomorrow"
    return day.strftime("%A, %B ") + str(day.day)


def _spoken_clock(value) -> str:
    """time(17, 0) → '5pm', time(14, 30) → '2:30pm'."""
    hour = value.hour % 12 or 12
    minutes = f":{value.minute:02d}" if value.minute else ""
    return f"{hour}{minutes}{'am' if value.hour < 12 else 'pm'}"


def fits_window(offered: str, wanted: str) -> bool:
    """Whether an offered time (e.g. '6pm') falls inside the window the user asked for."""
    if not wanted:
        return True
    start, end = time_window(wanted)
    return start <= parse_time(offered) <= end


def _missing_call() -> Response:
    twiml = VoiceResponse()
    twiml.say("Sorry, this call has expired. Goodbye.", voice=POLLY_VOICE)
    twiml.hangup()
    return Response(str(twiml), media_type="application/xml")


# ── Outbound booking calls ────────────────────────────────────────────────────

@router.post("/outbound")
async def outbound_answered(cid: str, form: dict = Depends(twilio_form)):
    """Twilio requests this when the business picks up."""
    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()

    who = f"my client {call['client_name']}" if call.get("client_name") else "a client"
    opening = (
        f"Hi, this is Jarvis, an AI assistant calling on behalf of {who}. "
        f"I'd like to book a {call['service']} for {_spoken_date(call['date'])}, "
        f"ideally in the {call['time']}. Do you have anything available?"
    )
    await voice_calls.update_call(cid, status="in-progress", call_sid=form.get("CallSid") or call.get("call_sid"))
    await voice_calls.append_turn(cid, "assistant", opening)
    return await _speak_and_listen(opening, f"/voice/booking-respond?cid={cid}")


async def _extract_signal(utterance: str, call: dict) -> dict:
    context = {
        "we_want": {"service": call.get("service"), "date": call.get("date"), "time": call.get("time")},
        "recent_transcript": [{"role": t["role"], "content": t["content"]} for t in call.get("transcript", [])[-6:]],
        "business_just_said": utterance,
    }
    try:
        return await complete_json(BOOKING_EXTRACTOR_PROMPT, json.dumps(context), max_tokens=200, temperature=0)
    except LLMError as exc:
        logger.error("Booking extractor failed: %s", exc)
        return {"asked_for": "other", "update_state": {}}


def booking_reply(signal: dict, call: dict, utterance: str, phone: str = "") -> tuple[str, dict, str | None]:
    """Deterministic reply to the business, so the agent never invents details.

    Returns (what to say, fields to save on the call, final status if the call should end).
    """
    asked = signal.get("asked_for") or "other"
    updates = {k: v for k, v in (signal.get("update_state") or {}).items() if v}
    name = call.get("client_name") or ""
    booked = call.get("booked_time")
    date_text = _spoken_date(call.get("date", ""))
    patch: dict = {}
    goodbye = "Perfect, thank you so much. Have a great day — goodbye!"

    if asked == "client_name":
        return (f"It's for {name}." if name else "Please put it under Jarvis — my client will confirm on arrival."), patch, None
    if asked == "phone":
        return (f"The number is {phone}." if phone else "You can reach us at the number I'm calling from."), patch, None
    if asked == "client_details":
        parts = [f"It's for {name}." if name else "Please put it under Jarvis.",
                 f"The number is {phone}." if phone else "You can reach us at the number I'm calling from."]
        return " ".join(parts), patch, None
    if asked == "service":
        return f"It's for a {call.get('service') or 'standard appointment'}.", patch, None
    if asked in ("date", "time"):
        return f"{date_text}, ideally in the {call.get('time') or 'afternoon'}.", patch, None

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
                    f"Is there anything between {_spoken_clock(start)} and {_spoken_clock(end)}?"), patch, None
        patch["booked_time"] = offered
        patch["outside_window"] = not fits_window(offered, wanted)
        who = f" for {name}" if name else ""
        return f"{offered} works. Please book that{who}.", patch, None

    if asked == "confirm":
        if booked:
            return goodbye, patch, "booked"
        if offered := find_offered_time(utterance):
            patch["booked_time"] = offered
            return goodbye, patch, "booked"
        return "Great — what time is that booked for?", patch, None

    if asked == "unavailable":
        return "No problem, thanks for checking. Have a good day — goodbye!", patch, "unavailable"

    if booked:
        return f"Just to confirm — that's {booked} on {date_text}?", patch, None
    return f"Do you have anything on {date_text} in the {call.get('time') or 'afternoon'}?", patch, None


async def _record_booking(call: dict) -> None:
    """After a confirmed booking: add it to the calendar and update the task."""
    message = f"Booked with {call.get('business_name')} at {call.get('booked_time')}"
    if call.get("outside_window"):
        message += f" (outside your preferred {call.get('time')})"
        # Only the requested window was checked before the call.
        free = await check_calendar({"user_id": call.get("user_id"), "date": call.get("date"),
                                     "time_range": call.get("booked_time")})
        if free.get("available") is False:
            message += " — this clashes with something on your calendar"
    calendar = await add_to_calendar({
        "user_id": call.get("user_id"),
        "business_name": call.get("business_name"),
        "service": call.get("service"),
        "date": call.get("date"),
        "booked_time": call.get("booked_time"),
    })
    await finish_call(
        call.get("task_id"),
        message=message,
        booked_time=call.get("booked_time"),
        calendar_output=calendar,
    )


@router.post("/booking-respond")
async def booking_respond(cid: str, background: BackgroundTasks, form: dict = Depends(twilio_form)):
    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()
    action = f"/voice/booking-respond?cid={cid}"
    heard = (form.get("SpeechResult") or "").strip()

    if not heard:
        silences = call.get("silences", 0) + 1
        await voice_calls.update_call(cid, silences=silences)
        if silences >= MAX_SILENCES:
            await voice_calls.update_call(cid, status="no-answer")
            background.add_task(finish_call, call.get("task_id"), message="Nobody answered on the call")
            return await _speak_and_hang_up("I'm having trouble hearing you, so I'll call back later. Goodbye!")
        return await _speak_and_listen("Sorry, I didn't catch that — could you say it again?", action)

    call = await voice_calls.append_turn(cid, "user", heard)
    signal = await _extract_signal(heard, call)
    context = await build_user_context(call.get("user_id"))
    reply, patch, final_status = booking_reply(signal, call, heard, phone=context.get("phone", ""))

    if not final_status and len(call["transcript"]) >= settings.MAX_CALL_TURNS * 2:
        reply, final_status = "Thanks for your time — I'll follow up later. Goodbye!", "ended"

    call = await voice_calls.update_call(cid, silences=0, **patch)
    await voice_calls.append_turn(cid, "assistant", reply)

    if final_status:
        await voice_calls.update_call(cid, status=final_status)
        if final_status == "booked":
            background.add_task(_record_booking, call)
        else:
            message = (f"{call.get('business_name')} had no availability" if final_status == "unavailable"
                       else "The call ended without a booking")
            background.add_task(finish_call, call.get("task_id"), message=message)
        return await _speak_and_hang_up(reply)
    return await _speak_and_listen(reply, action)


@router.post("/status-callback")
async def status_callback(cid: str, form: dict = Depends(twilio_form)):
    call = await voice_calls.get_call(cid)
    status = form.get("CallStatus", "")
    if call is None or not status:
        return Response(status_code=204)
    if call.get("status") in voice_calls.ACTIVE_STATUSES:
        if status in TERMINAL_TWILIO:
            final = "ended" if status == "completed" else status
            await voice_calls.update_call(cid, status=final)
            if final == "ended" and not call.get("transcript"):
                # Answered, but our webhook was never asked what to say. On Twilio trial
                # accounts that means the trial message wasn't followed by a key press.
                message = ("The call ended before Jarvis could speak — on a Twilio trial account, "
                           "press any key after the trial message")
            else:
                message = f"Call {final.replace('-', ' ')} — nothing was booked"
            await finish_call(call.get("task_id"), message=message)
        else:
            await voice_calls.update_call(cid, status=status)
    return Response(status_code=204)


# ── Inbound calls ─────────────────────────────────────────────────────────────

@router.post("/incoming")
async def incoming(form: dict = Depends(twilio_form)):
    user_id = await find_user_by_phone(form.get("From", ""))
    context = await build_user_context(user_id)
    call = await voice_calls.create_call(
        user_id=user_id, direction="inbound", status="in-progress",
        call_sid=form.get("CallSid"), business_name=form.get("From", "Caller"),
    )
    greeting = (f"Hi {context['name']}, it's Jarvis. How can I help?" if user_id and context.get("name")
                else "Hello, this is Jarvis, a personal AI assistant. How can I help you today?")
    await voice_calls.append_turn(call["call_id"], "assistant", greeting)
    return await _speak_and_listen(greeting, f"/voice/inbound-respond?cid={call['call_id']}")


@router.post("/inbound-respond")
async def inbound_respond(cid: str, form: dict = Depends(twilio_form)):
    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()
    action = f"/voice/inbound-respond?cid={cid}"
    heard = (form.get("SpeechResult") or "").strip()

    if not heard:
        silences = call.get("silences", 0) + 1
        await voice_calls.update_call(cid, silences=silences)
        if silences >= MAX_SILENCES:
            await voice_calls.update_call(cid, status="ended")
            return await _speak_and_hang_up("I can't hear you, so I'll let you go. Goodbye!")
        return await _speak_and_listen("I'm still here — go ahead.", action)

    call = await voice_calls.append_turn(cid, "user", heard)
    if any(word in heard.lower() for word in GOODBYES):
        await voice_calls.update_call(cid, status="ended")
        await voice_calls.append_turn(cid, "assistant", "Talk soon. Goodbye!")
        return await _speak_and_hang_up("Talk soon. Goodbye!")

    context = await build_user_context(call.get("user_id"))
    about = (f"The caller is {context['name']}, who lives in {context['location']}."
             if call.get("user_id") and context.get("name") else "The caller is not a known user.")
    messages = [{"role": "system", "content": INBOUND_PROMPT.format(about_user=about)}]
    messages += [{"role": t["role"], "content": t["content"]} for t in call["transcript"][-12:]]
    try:
        reply = (await complete_chat(messages)).replace("*", "").replace("#", "")
    except LLMError:
        reply = "Sorry, I'm having a little trouble right now. Could you try again in a moment?"

    await voice_calls.update_call(cid, silences=0)
    await voice_calls.append_turn(cid, "assistant", reply)
    return await _speak_and_listen(reply, action)


# ── Audio + dashboard ─────────────────────────────────────────────────────────

@router.get("/audio/{filename}")
async def audio(filename: str):
    path = _audio_dir() / filename
    if not AUDIO_NAME.match(filename) or not path.is_file():
        raise HTTPException(status_code=404, detail="Audio not found")
    return FileResponse(path, media_type="audio/mpeg")


@router.get("/calls")
async def list_calls(user: dict = Depends(get_current_user)):
    return {"calls": [voice_calls.summarize(c) for c in await voice_calls.list_calls(user["sub"])]}


@router.get("/active")
async def active_calls(user: dict = Depends(get_current_user)):
    calls = await voice_calls.list_calls(user["sub"], active_only=True)
    return {"active_calls": [voice_calls.summarize(c) for c in calls]}


@router.get("/calls/{call_id}")
async def get_call(call_id: str, user: dict = Depends(get_current_user)):
    call = await voice_calls.get_call(call_id)
    if call is None or call.get("user_id") != user["sub"]:
        raise HTTPException(status_code=404, detail="Call not found")
    return {**voice_calls.summarize(call), "transcript": call.get("transcript", [])}
