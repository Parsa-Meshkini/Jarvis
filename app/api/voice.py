"""Twilio voice webhooks and the dashboard's call endpoints.

Outbound call:   /voice/outbound → /voice/booking-respond (loop) → hang up
Hold for me:     /voice/outbound → /voice/hold-respond (loop) → conference,
                 then the user's leg: /voice/hold-connect → /voice/hold-accept
Lower my bill:   /voice/outbound → /voice/hold-respond (loop) → /voice/booking-respond (loop),
                 and the same conference if the agent needs the account holder
Inbound call:    /voice/incoming → /voice/inbound-respond (loop), when the user calls
Screened call:   /voice/incoming → /voice/screen-respond (loop), anyone else (app/services/screening.py)
Briefing call:   /voice/briefing → /voice/briefing-respond (loop), app/services/briefing.py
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
from twilio.twiml.voice_response import Dial, Gather, VoiceResponse

from app.agents.memory import build_user_context, find_user_by_phone
from app.agents.prompts import INBOUND_PROMPT
from app.core import ratelimit
from app.core.config import settings
from app.core.public_url import get_public_url
from app.services import audio_cache, bill_flow, briefing, call_flow, hold_flow, screening, voice_calls, voices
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
    return audio_cache.audio_dir()


async def _elevenlabs_url(text: str, public_url: str, voice_id: str) -> str | None:
    if not (settings.ELEVENLABS_API_KEY and public_url):
        return None
    name = hashlib.sha256(f"{voice_id}:{text}".encode()).hexdigest()[:32] + ".mp3"
    path = _audio_dir() / name
    if path.exists():
        audio_cache.touch(path)
    else:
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
    if call.get("purpose") in hold_flow.HOLD_PURPOSES:
        # Don't talk yet: there's usually a phone menu first.
        await voice_calls.update_call(cid, **hold_flow.answered(), call_sid=form.get("CallSid") or call.get("call_sid"))
        return await _hold_twiml(cid, hold_flow.Move("listen"), call.get("voice"))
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
    respond = bill_flow.negotiate if call.get("purpose") == "bills" else call_flow.respond
    reply, patch, final_status = await respond(call, heard)
    if not final_status and len(call["transcript"]) - call.get("talk_from", 0) >= settings.MAX_CALL_TURNS * 2:
        reply, final_status = "Thanks for your time, I'll follow up later. Goodbye!", "ended"

    call = await voice_calls.update_call(cid, silences=0, **patch)
    await voice_calls.append_turn(cid, "assistant", reply)
    if final_status == "transfer":
        # The agent needs the account holder: same warm transfer as hold for me.
        background.add_task(hold_flow.call_user, call)
        return await _hold_twiml(cid, hold_flow.Move("transfer", text=reply), call.get("voice"))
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
        if status not in TERMINAL_TWILIO and call.get("status") in voice_calls.HOLD_PHASES:
            return Response(status_code=204)  # the hold flow tracks its own phase
        if status in TERMINAL_TWILIO:
            final = "ended" if status == "completed" else status
            call = await voice_calls.update_call(cid, status=final)
            background.add_task(call_flow.finish, call, final)
        else:
            await voice_calls.update_call(cid, status=status)
    return Response(status_code=204)


# ── Hold for me ───────────────────────────────────────────────────────────────

def _conference(cid: str) -> str:
    return f"jarvis-hold-{cid}"


async def _hold_twiml(cid: str, move: hold_flow.Move, voice: str | None = None) -> Response:
    """TwiML for the company leg: act on the menu or keep listening."""
    public_url = await get_public_url()
    twiml = VoiceResponse()
    if move.kind == "end":
        twiml.hangup()
        return Response(str(twiml), media_type="application/xml")
    if move.kind == "talk":
        return await _speak_and_listen(move.text, f"/voice/booking-respond?cid={cid}", voice)
    if move.kind == "transfer":
        await _say(twiml, move.text, public_url, voice)
        dial = Dial()
        # They hear hold music until the user joins; the call ends when either side leaves.
        dial.conference(_conference(cid), start_conference_on_enter=False, end_conference_on_exit=True, beep=False)
        twiml.append(dial)
        return Response(str(twiml), media_type="application/xml")
    if move.kind == "press":
        twiml.play(digits=f"w{move.digits}")
    elif move.kind == "say":
        await _say(twiml, move.text, public_url, voice)
    gather = Gather(
        input="dtmf speech", action=f"{public_url}/voice/hold-respond?cid={cid}", method="POST",
        timeout=6 if move.kind in ("press", "say", "confirm") else 15,
        speech_timeout="auto", speech_model="phone_call", language="en-US", action_on_empty_result=True,
    )
    if move.kind == "confirm":
        await _say(gather, move.text, public_url, voice)
    twiml.append(gather)
    return Response(str(twiml), media_type="application/xml")


@router.post("/hold-respond")
async def hold_respond(cid: str, background: BackgroundTasks, form: dict = Depends(twilio_form)):
    """Each thing the company's line says while Jarvis works through the menu and waits on hold."""
    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()
    heard = (form.get("SpeechResult") or "").strip()
    move, patch = await hold_flow.next_move(call, heard)

    if patch.get("heard_lines"):  # only new lines, so 30 minutes of repeats don't flood the transcript
        await voice_calls.append_turn(cid, "user", heard)
    call = await voice_calls.update_call(cid, **patch)
    if move.kind == "press":
        await voice_calls.append_turn(cid, "assistant", f"(pressed {move.digits})")
    elif move.text:
        await voice_calls.append_turn(cid, "assistant", move.text)

    if move.final:
        call = await voice_calls.update_call(cid, status=move.final)
        background.add_task(call_flow.finish, call, move.final)
    elif move.kind == "transfer":
        background.add_task(hold_flow.call_user, call)
    return await _hold_twiml(cid, move, call.get("voice"))


@router.post("/hold-connect")
async def hold_connect(cid: str, form: dict = Depends(twilio_form)):
    """The user picked up Jarvis's call: check it's them (not voicemail) before joining."""
    call = await voice_calls.get_call(cid)
    if call is None or call.get("status") != "transferring":
        return _missing_call()
    public_url = await get_public_url()
    client = call_flow._name(call.get("client_name"))
    twiml = VoiceResponse()
    gather = Gather(input="dtmf", num_digits=1, timeout=8, action=f"{public_url}/voice/hold-accept?cid={cid}",
                    method="POST", action_on_empty_result=True)
    await _say(gather, f"Hi{' ' + client if client else ''}, it's Jarvis. A person from {call['business_name']} is "
                       "on the line for you. Press 1 to talk to them.", public_url, call.get("voice"))
    twiml.append(gather)
    return Response(str(twiml), media_type="application/xml")


@router.post("/hold-accept")
async def hold_accept(cid: str, background: BackgroundTasks, form: dict = Depends(twilio_form)):
    call = await voice_calls.get_call(cid)
    if call is None or call.get("status") != "transferring":
        return _missing_call()
    if not form.get("Digits"):
        background.add_task(hold_flow.missed_user, call)
        return await _speak_and_hang_up("Okay, I'll let them go. Goodbye!", call.get("voice"))
    await voice_calls.update_call(cid, status="connected", transferred=True)
    await voice_calls.append_turn(cid, "assistant", "(connected you)")
    twiml = VoiceResponse()
    await _say(twiml, "Connecting you now.", await get_public_url(), call.get("voice"))
    dial = Dial()
    dial.conference(_conference(cid), start_conference_on_enter=True, end_conference_on_exit=True, beep=False)
    twiml.append(dial)
    return Response(str(twiml), media_type="application/xml")


@router.post("/hold-user-status")
async def hold_user_status(cid: str, background: BackgroundTasks, form: dict = Depends(twilio_form)):
    """The call to the user ended: if they never joined, let the person waiting go."""
    call = await voice_calls.get_call(cid)
    if call and call.get("status") == "transferring" and form.get("CallStatus") in TERMINAL_TWILIO:
        background.add_task(hold_flow.missed_user, call)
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

    # Each screened call is several LLM turns plus Twilio time; a robocaller
    # redialling shouldn't run that up. Rejected calls aren't billed.
    within, _ = await ratelimit.allow("screen", f"{owner}:{caller or 'unknown'}", settings.SCREEN_CALLS_PER_HOUR, 3600)
    if not within:
        await voice_calls.create_call(**fields, status="blocked", category="spam",
                                      summary="Called too many times in an hour, the call was rejected")
        twiml = VoiceResponse()
        twiml.reject()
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


# ── Morning briefing ──────────────────────────────────────────────────────────

MAX_BRIEFING_REQUESTS = 3


@router.post("/briefing")
async def briefing_answered(cid: str, form: dict = Depends(twilio_form)):
    """The user picked up their morning briefing call."""
    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()
    line = f"{call.get('briefing') or 'Good morning, it is Jarvis.'} {briefing.ASK}"
    await voice_calls.update_call(cid, status="in-progress", call_sid=form.get("CallSid") or call.get("call_sid"))
    await voice_calls.append_turn(cid, "assistant", line)
    return await _speak_and_listen(line, f"/voice/briefing-respond?cid={cid}", call.get("voice"))


@router.post("/briefing-respond")
async def briefing_respond(cid: str, request: Request, background: BackgroundTasks,
                           form: dict = Depends(twilio_form)):
    """Anything the user asks for becomes a normal task (which still needs their OK before any call)."""
    from app.api.routes import _queue

    call = await voice_calls.get_call(cid)
    if call is None:
        return _missing_call()
    action = f"/voice/briefing-respond?cid={cid}"
    heard = (form.get("SpeechResult") or "").strip()
    requests = call.get("requests") or []

    async def wrap_up(text: str) -> Response:
        summary = ("Read your briefing. You asked for: " + "; ".join(f"“{r}”" for r in requests)
                   if requests else "Read your briefing.")
        await voice_calls.update_call(cid, status="ended", summary=summary)
        await voice_calls.append_turn(cid, "assistant", text)
        return await _speak_and_hang_up(text, call.get("voice"))

    if not heard:
        silences = call.get("silences", 0) + 1
        await voice_calls.update_call(cid, silences=silences)
        if silences >= 2:
            return await wrap_up("Okay, have a great day!")
        return await _speak_and_listen("Anything you'd like me to change? Or say no thanks.", action, call.get("voice"))

    call = await voice_calls.append_turn(cid, "user", heard)
    if briefing.is_done(heard):
        return await wrap_up("Sounds good, have a great day!")

    task_id = await briefing.create_task(call["user_id"], heard)
    await _queue(request, background, task_id)
    requests = [*requests, heard]
    await voice_calls.update_call(cid, silences=0, requests=requests, task_ids=[*(call.get("task_ids") or []), task_id])
    on_it = ("Got it, I'm on it. Any call it needs will wait for your OK in the dashboard."
             if settings.REQUIRE_CALL_APPROVAL else "Got it, I'm on it, you can follow along in the dashboard.")
    if len(requests) >= MAX_BRIEFING_REQUESTS:
        return await wrap_up(f"{on_it} Have a great day!")
    reply = f"{on_it} Anything else?"
    await voice_calls.append_turn(cid, "assistant", reply)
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


@router.post("/calls/{call_id}/hangup")
async def hang_up(call_id: str, user: dict = Depends(get_current_user)):
    """End a live call from the dashboard. Jarvis won't move on to another business."""
    call = await voice_calls.get_call(call_id)
    if call is None or call.get("user_id") != user["sub"]:
        raise HTTPException(status_code=404, detail="Call not found")
    if voice_calls.status_of(call) not in voice_calls.ACTIVE_STATUSES:
        raise HTTPException(status_code=409, detail="That call has already ended")
    return voice_calls.summarize(await call_flow.stop_call(call))
