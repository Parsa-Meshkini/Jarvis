"""Twilio voice webhooks and the dashboard's call endpoints.

Outbound call:   /voice/outbound → /voice/booking-respond (loop) → hang up
Inbound call:    /voice/incoming → /voice/inbound-respond (loop), when the user calls
Screened call:   /voice/incoming → /voice/screen-respond (loop), anyone else (app/services/screening.py)
Call progress:   /voice/status-callback

What Jarvis says on outbound calls lives in app/services/call_flow.py.
"""
import asyncio
import hashlib
import logging
import re
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Gather, VoiceResponse

from app.agents.memory import build_user_context, find_user_by_phone
from app.agents.prompts import INBOUND_PROMPT
from app.core.config import settings
from app.core.public_url import get_public_url
from app.services import call_flow, screening, voice_calls, voices
from app.services.auth_service import get_current_user
from app.services.llm_service import LLMError, complete_chat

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


async def _elevenlabs_url(text: str, public_url: str, voice_id: str) -> str | None:
    if not (settings.ELEVENLABS_API_KEY and public_url):
        return None
    name = hashlib.sha256(f"{voice_id}:{text}".encode()).hexdigest()[:32] + ".mp3"
    path = _audio_dir() / name
    if not path.exists():
        def synthesize() -> None:
            from elevenlabs.client import ElevenLabs

            audio = ElevenLabs(api_key=settings.ELEVENLABS_API_KEY).text_to_speech.convert(
                text=text, voice_id=voice_id, model_id="eleven_flash_v2_5",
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


async def _say(target, text: str, public_url: str, voice: str | None = None) -> None:
    if audio := await _elevenlabs_url(text, public_url, voice or settings.ELEVENLABS_VOICE_ID):
        target.play(audio)
    else:
        target.say(text, voice=POLLY_VOICE)


async def _speak_and_listen(text: str, action: str, voice: str | None = None) -> Response:
    public_url = await get_public_url()
    twiml = VoiceResponse()
    gather = Gather(
        input="speech", action=f"{public_url}{action}", method="POST",
        speech_timeout="auto", speech_model="phone_call", language="en-US",
        action_on_empty_result=True,
    )
    await _say(gather, text, public_url, voice)
    twiml.append(gather)
    return Response(str(twiml), media_type="application/xml")


async def _speak_and_hang_up(text: str, voice: str | None = None) -> Response:
    twiml = VoiceResponse()
    await _say(twiml, text, await get_public_url(), voice)
    twiml.hangup()
    return Response(str(twiml), media_type="application/xml")


def _missing_call() -> Response:
    twiml = VoiceResponse()
    twiml.say("Sorry, this call has expired. Goodbye.", voice=POLLY_VOICE)
    twiml.hangup()
    return Response(str(twiml), media_type="application/xml")


# ── Outbound calls ────────────────────────────────────────────────────────────

@router.post("/outbound")
async def outbound_answered(cid: str, form: dict = Depends(twilio_form)):
    """Twilio requests this when the business picks up."""
    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()
    line = call_flow.opening(call)
    await voice_calls.update_call(cid, status="in-progress", call_sid=form.get("CallSid") or call.get("call_sid"))
    await voice_calls.append_turn(cid, "assistant", line)
    return await _speak_and_listen(line, f"/voice/booking-respond?cid={cid}", call.get("voice"))


@router.post("/booking-respond")
async def booking_respond(cid: str, background: BackgroundTasks, form: dict = Depends(twilio_form)):
    """Each turn of an outbound call, whatever its purpose."""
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
            background.add_task(call_flow.finish, call, "no-answer")
            return await _speak_and_hang_up("I'm having trouble hearing you, so I'll call back later. Goodbye!", call.get("voice"))
        return await _speak_and_listen("Sorry, I didn't catch that, could you say it again?", action, call.get("voice"))

    call = await voice_calls.append_turn(cid, "user", heard)
    reply, patch, final_status = await call_flow.respond(call, heard)
    if not final_status and len(call["transcript"]) >= settings.MAX_CALL_TURNS * 2:
        reply, final_status = "Thanks for your time, I'll follow up later. Goodbye!", "ended"

    call = await voice_calls.update_call(cid, silences=0, **patch)
    await voice_calls.append_turn(cid, "assistant", reply)
    if final_status:
        call = await voice_calls.update_call(cid, status=final_status)
        background.add_task(call_flow.finish, call, final_status)
        return await _speak_and_hang_up(reply, call.get("voice"))
    return await _speak_and_listen(reply, action, call.get("voice"))


@router.post("/status-callback")
async def status_callback(cid: str, background: BackgroundTasks, form: dict = Depends(twilio_form)):
    call = await voice_calls.get_call(cid)
    status = form.get("CallStatus", "")
    if call is None or not status:
        return Response(status_code=204)
    if call.get("status") in voice_calls.ACTIVE_STATUSES:
        if status in TERMINAL_TWILIO:
            final = "ended" if status == "completed" else status
            call = await voice_calls.update_call(cid, status=final)
            background.add_task(call_flow.finish, call, final)
        else:
            await voice_calls.update_call(cid, status=status)
    return Response(status_code=204)


# ── Inbound calls ─────────────────────────────────────────────────────────────

@router.post("/incoming")
async def incoming(form: dict = Depends(twilio_form)):
    user_id = await find_user_by_phone(form.get("From", ""))
    if user_id is None and (owner := await screening.owner_id()):
        return await _screen(form, owner)
    context = await build_user_context(user_id)
    call = await voice_calls.create_call(
        user_id=user_id, direction="inbound", purpose="chat", status="in-progress",
        call_sid=form.get("CallSid"), business_name=form.get("From", "Caller"), voice=await voices.voice_for(user_id),
    )
    greeting = (f"Hi {context['name']}, it's Jarvis. How can I help?" if user_id and context.get("name")
                else "Hello, this is Jarvis, a personal AI assistant. How can I help you today?")
    await voice_calls.append_turn(call["call_id"], "assistant", greeting)
    return await _speak_and_listen(greeting, f"/voice/inbound-respond?cid={call['call_id']}", call.get("voice"))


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
            return await _speak_and_hang_up("I can't hear you, so I'll let you go. Goodbye!", call.get("voice"))
        return await _speak_and_listen("I'm still here, go ahead.", action, call.get("voice"))

    call = await voice_calls.append_turn(cid, "user", heard)
    if any(word in heard.lower() for word in GOODBYES):
        await voice_calls.update_call(cid, status="ended")
        await voice_calls.append_turn(cid, "assistant", "Talk soon. Goodbye!")
        return await _speak_and_hang_up("Talk soon. Goodbye!", call.get("voice"))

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
    return await _speak_and_listen(reply, action, call.get("voice"))


# ── Call screening ────────────────────────────────────────────────────────────

async def _screen(form: dict, owner: str) -> Response:
    """Someone other than the user called: block, put through, or take a message."""
    caller = form.get("From", "")
    fields = {"user_id": owner, "direction": "inbound", "purpose": "screen", "call_sid": form.get("CallSid"),
              "business_name": caller or "Unknown caller", "caller_number": caller}
    rule = await screening.rule_for(owner, caller)

    if rule == "block":
        await voice_calls.create_call(**fields, status="blocked", summary="Blocked number, the call was rejected")
        twiml = VoiceResponse()
        twiml.reject()  # rejected calls aren't billed
        return Response(str(twiml), media_type="application/xml")

    phone = (await build_user_context(owner)).get("phone")
    if rule == "allow" and phone:
        await voice_calls.create_call(**fields, status="forwarded", summary="On your allow list, put straight through")
        twiml = VoiceResponse()
        twiml.say("One moment, putting you through.", voice=POLLY_VOICE)
        twiml.dial(phone, caller_id=caller or None)
        return Response(str(twiml), media_type="application/xml")

    name = await screening.owner_name(owner)
    call = await voice_calls.create_call(**fields, status="in-progress", owner_name=name, category="unknown",
                                         voice=await voices.voice_for(owner))
    line = screening.greeting(name)
    await voice_calls.append_turn(call["call_id"], "assistant", line)
    return await _speak_and_listen(line, f"/voice/screen-respond?cid={call['call_id']}", call.get("voice"))


@router.post("/screen-respond")
async def screen_respond(cid: str, form: dict = Depends(twilio_form)):
    """Each turn of a screened call, until Jarvis has the message."""
    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()
    action = f"/voice/screen-respond?cid={cid}"
    heard = (form.get("SpeechResult") or "").strip()

    if not heard:
        silences = call.get("silences", 0) + 1
        await voice_calls.update_call(cid, silences=silences)
        if silences >= MAX_SILENCES:
            await voice_calls.update_call(cid, status="ended")
            return await _speak_and_hang_up("I can't hear you, so I'll let you go. Goodbye!", call.get("voice"))
        return await _speak_and_listen("Sorry, I didn't catch that. Who's calling, please?", action, call.get("voice"))

    call = await voice_calls.append_turn(cid, "user", heard)
    reply, patch, done = await screening.respond(call, heard)
    await voice_calls.update_call(cid, silences=0, **patch)
    await voice_calls.append_turn(cid, "assistant", reply)
    if done:
        await voice_calls.update_call(cid, status="screened")
        return await _speak_and_hang_up(reply, call.get("voice"))
    return await _speak_and_listen(reply, action, call.get("voice"))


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
