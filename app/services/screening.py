"""Call screening: Jarvis answers the Twilio number for callers who aren't the user.

The number belongs to one account (see `owner_id`). For anyone else who calls,
Jarvis says it's an AI assistant, asks who's calling and why, takes a message
and classifies the call. Each turn's details are saved on the call record as
they come in, so a caller hanging up early still leaves a useful message.

Numbers on the owner's allow list are put straight through to their phone,
numbers on the block list are rejected before Twilio bills a minute.
"""
import json
import logging
import re
import uuid

from sqlalchemy import delete, select

from app.agents.memory import build_user_context
from app.agents.prompts import SCREEN_PROMPT
from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import ScreenRule, User
from app.services.llm_service import LLMError, complete_json

logger = logging.getLogger(__name__)

CATEGORIES = ("appointment", "delivery", "business", "personal", "spam", "unknown")
ACTIONS = ("allow", "block")
# Whole words only, so a name like "Byers" doesn't end the call.
GOODBYES = re.compile(r"\b(goodbye|bye|that's all|that is all)\b", re.I)
FIELDS = ("caller_name", "reason", "message", "callback", "summary")


def digits(phone: str | None) -> str:
    """Comparable form of a phone number: its last 10 digits."""
    return "".join(c for c in phone or "" if c.isdigit())[-10:]


# ── Who owns the number ───────────────────────────────────────────────────────

async def owner_id() -> str | None:
    """The account the Twilio number screens calls for.

    SCREENING_OWNER_EMAIL picks it explicitly; otherwise it's the first account
    created, which is the usual single-user setup.
    """
    if not settings.CALL_SCREENING:
        return None
    async with AsyncSessionLocal() as db:
        query = select(User)
        if settings.SCREENING_OWNER_EMAIL:
            query = query.where(User.email == settings.SCREENING_OWNER_EMAIL.strip().lower())
        result = await db.execute(query.order_by(User.created_at).limit(1))
        user = result.scalar_one_or_none()
        return str(user.id) if user else None


async def owner_name(user_id: str) -> str:
    context = await build_user_context(user_id)
    if context.get("name"):
        return context["name"].split()[0]
    try:
        async with AsyncSessionLocal() as db:
            user = await db.get(User, uuid.UUID(str(user_id)))
            return user.name.split()[0] if user and user.name else ""
    except (ValueError, TypeError):
        return ""


# ── Allow and block lists ─────────────────────────────────────────────────────

async def list_rules(user_id: str) -> list[ScreenRule]:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(ScreenRule).where(ScreenRule.user_id == user_id)
                                  .order_by(ScreenRule.created_at))
        return list(result.scalars().all())


async def set_rule(user_id: str, phone: str, action: str, label: str | None = None) -> ScreenRule:
    """Allow or block a number, replacing any earlier rule for it."""
    key = digits(phone)
    if len(key) < 7:
        raise ValueError("That doesn't look like a phone number")
    if action not in ACTIONS:
        raise ValueError("Choose allow or block")
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(ScreenRule).where(ScreenRule.user_id == user_id, ScreenRule.phone == key))
        rule = result.scalar_one_or_none()
        if rule is None:
            rule = ScreenRule(user_id=user_id, phone=key)
            db.add(rule)
        rule.action = action
        rule.label = (label or "").strip()[:100] or rule.label
        await db.commit()
        await db.refresh(rule)
        return rule


async def delete_rule(user_id: str, rule_id: str) -> bool:
    try:
        key = uuid.UUID(str(rule_id))
    except ValueError:
        return False
    async with AsyncSessionLocal() as db:
        result = await db.execute(delete(ScreenRule).where(ScreenRule.id == key, ScreenRule.user_id == user_id))
        await db.commit()
        return result.rowcount > 0


async def rule_for(user_id: str, phone: str | None) -> str | None:
    """"allow", "block" or None for a caller's number."""
    key = digits(phone)
    if len(key) < 7:
        return None
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(ScreenRule.action).where(ScreenRule.user_id == user_id,
                                                                  ScreenRule.phone == key))
        return result.scalar_one_or_none()


# ── The conversation ──────────────────────────────────────────────────────────

def greeting(name: str) -> str:
    if name:
        return (f"Hi, you've reached {name}. This is Jarvis, {name}'s AI assistant. {name} can't pick up "
                "right now, may I ask who's calling and what it's about?")
    return ("Hi, this is Jarvis, an AI assistant answering for the person you called. "
            "May I ask who's calling and what it's about?")


def _clean(text) -> str:
    return str(text or "").replace("*", "").replace("#", "").strip()


def _category(value) -> str:
    value = str(value or "").strip().lower()
    return value if value in CATEGORIES else "unknown"


async def respond(call: dict, heard: str) -> tuple[str, dict, bool]:
    """(what Jarvis says next, fields to save on the call, whether the call ends)."""
    name = call.get("owner_name") or "them"
    transcript = call.get("transcript") or []
    callers_turns = sum(1 for t in transcript if t["role"] == "user")
    payload = {
        "FACTS": {"owner": call.get("owner_name") or "your user", "caller_number": call.get("caller_number") or "unknown",
                  "known_so_far": {k: call[k] for k in ("caller_name", "reason", "message") if call.get(k)}},
        "conversation": [{"speaker": "Jarvis" if t["role"] == "assistant" else "Caller", "text": t["content"]}
                         for t in transcript[-12:]],
        "caller_just_said": heard,
    }
    try:
        data = await complete_json(SCREEN_PROMPT, json.dumps(payload), max_tokens=300, temperature=0.3)
    except LLMError as exc:
        # Still take the message: what they said is the message.
        logger.warning("Screening model failed, taking a plain message: %s", exc)
        message = " ".join(filter(None, [call.get("message"), heard]))
        caller = call.get("caller_number") or "a caller"
        return (f"Thanks, I'll make sure {name} gets your message. Goodbye!",
                {"message": message, "summary": f"Message from {caller}: {message}"}, True)

    patch = {k: _clean(data[k]) for k in FIELDS if _clean(data.get(k)) and _clean(data.get(k)).lower() != "null"}
    category = _category(data.get("category"))
    if category != "unknown" or not call.get("category"):
        patch["category"] = category
    reply = _clean(data.get("reply")) or f"Thanks, I'll pass that on to {name}. Goodbye!"
    done = bool(data.get("done")) or category == "spam" or bool(GOODBYES.search(heard))

    if not done and callers_turns >= settings.MAX_SCREEN_TURNS:
        reply, done = f"Thanks, I've got all that and I'll pass it on to {name}. Goodbye!", True
    return reply, patch, done
