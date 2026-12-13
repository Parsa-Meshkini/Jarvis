""""Hold for me": get through a company's phone menu, wait on hold, then hand over to the user.

Also the first half of "lower my bill" (purpose "bills"): once a person answers,
app/services/bill_flow.py takes over the conversation instead of transferring.

The company leg listens in a loop (/voice/hold-respond). Each time the line says
something Jarvis decides what it was:

  menu   press a key or say a short phrase, chosen by the model for the user's goal
  hold   keep listening (silence, music, "your call is important to us", repeats)
  human  a live person: warm transfer, i.e. tell them to hold, put them in a
         conference, call the user and add them
  closed hang up

Deciding "human" is conservative: lines heard before, and lines that read like a
recording, are never a person, and unless the greeting sounds like one ("this is
Sam, how can I help?") Jarvis first asks whether it is talking to a real person.
Hold time is capped by settings.MAX_HOLD_MINUTES.
"""
import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from app.agents.prompts import HOLD_PROMPT
from app.core.config import settings
from app.core.public_url import get_public_url
from app.services import voice_calls
from app.services.llm_service import LLMError, complete_json

logger = logging.getLogger(__name__)

HOLD_PURPOSES = ("hold", "bills")
POLLY_VOICE = "Polly.Joanna-Neural"

# Recorded while waiting: no need to ask the model.
HOLD_RE = re.compile(
    r"\b(your call is (very )?important|please (continue to |stay on the line|remain on the line|hold)|"
    r"(all|none) of our (agents|representatives|advisors)|next available|estimated (wait|hold)|wait time|"
    r"calls are answered in the order|in the order (it was|they were) received|remain on the line|"
    r"thank you for (your )?(patience|holding|waiting)|did you know)\b", re.IGNORECASE)
# Sounds like a person introducing themselves.
GREETING_RE = re.compile(
    r"\b(this is|my name is|you'?re (speaking|talking) (to|with)|you'?ve reached \w+ (in|at|from)|"
    r"speaking,? how|who (am i|do i have the pleasure of) speaking)\b", re.IGNORECASE)
# Only recordings talk like this.
RECORDING_RE = re.compile(r"\b(press|para español|pour le français|dial|menu|option|say (yes|no|agent|representative))\b",
                          re.IGNORECASE)
AFFIRM_RE = re.compile(r"\b(yes|yeah|yep|yup|i am|i'm here|speaking|this is|real person|how (can|may) i help|"
                       r"sure|correct|of course)\b", re.IGNORECASE)
DIGITS_RE = re.compile(r"[^0-9*#]")


@dataclass
class Move:
    """What the company leg does next.

    kind: listen | press | say | confirm | transfer | talk | end
    """
    kind: str
    text: str | None = None
    digits: str | None = None
    final: str | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def e164(phone: str | None) -> str | None:
    """'(416) 555-0123' → '+14165550123'; None when it can't be a phone number."""
    text = (phone or "").strip()
    digits = "".join(c for c in text if c.isdigit())
    if text.startswith("+") and 8 <= len(digits) <= 15:
        return f"+{digits}"
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return None


def minutes_seconds(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _since(iso: str | None) -> float:
    if not iso:
        return 0.0
    return (_now() - datetime.fromisoformat(iso)).total_seconds()


def waited(call: dict) -> str:
    """How long Jarvis waited before a person picked up, like '12:04'."""
    start = call.get("answered_at")
    end = call.get("human_at")
    if not start:
        return "0:00"
    seconds = (datetime.fromisoformat(end) if end else _now()) - datetime.fromisoformat(start)
    return minutes_seconds(seconds.total_seconds())


def over_cap(call: dict) -> bool:
    return _since(call.get("answered_at")) > settings.MAX_HOLD_MINUTES * 60


def _normal(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


def _client(call: dict) -> str:
    from app.services.call_flow import _name
    return _name(call.get("client_name"))


# ── The company leg ───────────────────────────────────────────────────────────

def answered() -> dict:
    """Fields to save when the company picks up: start in their menu."""
    return {"status": "in-menu", "answered_at": _now().isoformat()}


def _hold(call: dict, patch: dict) -> tuple[Move, dict]:
    patch["status"] = "on-hold"
    if not call.get("hold_started_at"):
        patch["hold_started_at"] = _now().isoformat()
    return Move("listen"), patch


def on_human(call: dict, patch: dict) -> tuple[Move, dict]:
    """A real person is on the line."""
    patch.update(human_at=_now().isoformat())
    client = _client(call)
    if call.get("purpose") == "bills":
        from app.services import bill_flow
        # Turn limits and the model only look at the conversation from here on, not the menu.
        # (The greeting just heard is added to the transcript before Jarvis's opening.)
        greeting = 1 if patch.get("heard_lines") else 0
        patch.update(status="in-progress", talk_from=len(call.get("transcript") or []) + greeting)
        return Move("talk", text=bill_flow.opening(call, client)), patch
    patch["status"] = "transferring"
    return Move("transfer", text=(
        f"Hi, thanks for picking up! I'm Jarvis, an AI assistant calling for my client{', ' + client if client else ''}. "
        "Please hold one moment, I'm connecting you to them now.")), patch


async def next_move(call: dict, heard: str) -> tuple[Move, dict]:
    """What to do after the line said `heard` (empty for silence or music).

    Returns the move and the fields to save on the call.
    """
    patch: dict = {}
    if over_cap(call):
        return Move("end", final="hold-timeout"), patch

    heard = (heard or "").strip()
    line = _normal(heard)
    seen = call.get("heard_lines") or []
    repeat = bool(line) and line in seen
    if line and not repeat:
        patch["heard_lines"] = [*seen, line][-40:]

    if not line or repeat:
        return _hold(call, patch)
    if HOLD_RE.search(heard) and not GREETING_RE.search(heard):
        return _hold(call, patch)

    payload = {
        "GOAL": call.get("reason") or f"Talk to a person at {call.get('business_name')}",
        "heard_so_far": seen[-8:],
        "line_just_said": heard,
    }
    try:
        out = await complete_json(HOLD_PROMPT, json.dumps(payload), max_tokens=80, temperature=0)
    except LLMError as exc:
        logger.error("Hold classifier failed: %s", exc)
        return _hold(call, patch)

    kind = out.get("heard") or "hold"
    if kind == "human" and RECORDING_RE.search(heard):
        kind = "menu"

    if call.get("status") == "human-check" and kind in ("human", "hold") and (kind == "human" or AFFIRM_RE.search(heard)):
        return on_human(call, patch)
    if kind == "human":
        if GREETING_RE.search(heard):
            return on_human(call, patch)
        patch["status"] = "human-check"
        return Move("confirm", text="Hi there! Sorry, am I speaking with a real person?"), patch

    if kind == "closed":
        return Move("end", final="closed"), patch

    if kind == "menu":
        steps = (call.get("menu_steps") or 0) + 1
        if steps > settings.MAX_MENU_STEPS:
            return Move("end", final="stuck"), patch
        patch.update(status="in-menu", menu_steps=steps)
        digits = DIGITS_RE.sub("", str(out.get("press") or ""))[:6]
        phrase = " ".join(str(out.get("say") or "").replace("*", "").split())[:60]
        if digits:
            return Move("press", digits=digits), patch
        if phrase:
            return Move("say", text=phrase), patch
        return Move("listen"), patch

    return _hold(call, patch)


# ── Twilio REST: calling the user, letting the agent go ───────────────────────

def _twilio():
    from twilio.rest import Client
    return Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)


async def release_company(call: dict, text: str) -> None:
    """Say `text` to the person waiting in the conference, then hang up on them."""
    if not call.get("call_sid"):
        return
    from twilio.twiml.voice_response import VoiceResponse

    twiml = VoiceResponse()
    twiml.say(text, voice=POLLY_VOICE)
    twiml.hangup()
    try:
        await asyncio.to_thread(lambda: _twilio().calls(call["call_sid"]).update(twiml=str(twiml)))
    except Exception as exc:
        logger.error("Could not release call %s: %s", call["call_id"], exc)


async def missed_user(call: dict) -> None:
    """The user couldn't be reached: apologise to the agent and wrap up."""
    from app.services.call_flow import finish

    call = await voice_calls.update_call(call["call_id"], status="missed") or call
    await release_company(call, "I'm so sorry, I couldn't reach my client just now. They'll call back. "
                                "Thanks for your help, goodbye!")
    await finish(call, "missed")


async def call_user(call: dict) -> None:
    """Phone the user so they can join the person waiting in the conference."""
    cid = call["call_id"]
    to_number = e164(call.get("user_phone"))
    public_url = await get_public_url()
    if not to_number or not public_url:
        await missed_user(call)
        return

    def dial():
        return _twilio().calls.create(
            to=to_number,
            from_=settings.TWILIO_PHONE_NUMBER,
            url=f"{public_url}/voice/hold-connect?cid={cid}",
            method="POST",
            status_callback=f"{public_url}/voice/hold-user-status?cid={cid}",
            status_callback_event=["completed"],
            status_callback_method="POST",
            timeout=30,
            time_limit=settings.MAX_CONNECTED_MINUTES * 60,
        )

    try:
        user_leg = await asyncio.to_thread(dial)
    except Exception as exc:
        logger.error("Could not call the user for %s: %s", cid, exc)
        await missed_user(call)
        return
    await voice_calls.update_call(cid, user_call_sid=user_leg.sid)


# ── After the call ────────────────────────────────────────────────────────────

async def finish(call: dict, final_status: str) -> None:
    """Report how a hold call went on the task that started it."""
    business = call.get("business_name") or "the company"
    from app.services import bill_flow, call_flow
    if call.get("purpose") == "bills" and (outcome := await bill_flow.finish(call, final_status)):
        await call_flow.finish_call(call.get("task_id"), call.get("step_position"), outcome=outcome)
        return
    if call.get("transferred"):
        outcome = {"status": "connected",
                   "message": f"Connected you with a person at {business} after {waited(call)} on hold"}
    else:
        message = {
            "missed": f"A person at {business} picked up after {waited(call)}, but I couldn't reach you, "
                      "so I let them go",
            "hold-timeout": f"Gave up after {settings.MAX_HOLD_MINUTES} minutes on hold with {business}",
            "closed": f"{business} is closed or nobody was taking calls",
            "stuck": f"Got stuck in {business}'s phone menu",
        }.get(final_status, f"The call with {business} ended before a person answered")
        outcome = {"status": "failed", "message": message}
    await call_flow.finish_call(call.get("task_id"), call.get("step_position"), outcome=outcome)
