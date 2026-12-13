"""Which voice Jarvis speaks with on calls.

Only ElevenLabs' built-in ("premade") voices are offered: they work on the free
plan, and each comes with a free preview clip. When the monthly free characters
run out, calls fall back to Twilio's standard voice automatically.
"""
import logging
import time
import uuid

import httpx

from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import User

logger = logging.getLogger(__name__)

API = "https://api.elevenlabs.io/v1"
_cache: dict = {"at": 0.0, "voices": []}
CACHE_SECONDS = 3600


def _headers() -> dict:
    return {"xi-api-key": settings.ELEVENLABS_API_KEY}


async def list_voices() -> list[dict]:
    if not settings.ELEVENLABS_API_KEY:
        return []
    if time.time() - _cache["at"] < CACHE_SECONDS and _cache["voices"]:
        return _cache["voices"]
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            data = (await client.get(f"{API}/voices", headers=_headers())).json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.error("Could not list ElevenLabs voices: %s", exc)
        return _cache["voices"]
    voices = []
    for v in data.get("voices", []):
        if v.get("category") != "premade":
            continue
        name, _, style = v.get("name", "").partition(" - ")
        labels = v.get("labels") or {}
        voices.append({
            "voice_id": v["voice_id"],
            "name": name,
            "style": style,
            "gender": labels.get("gender"),
            "accent": labels.get("accent"),
            "age": (labels.get("age") or "").replace("_", " "),
            "preview_url": v.get("preview_url"),
        })
    _cache.update(at=time.time(), voices=sorted(voices, key=lambda v: v["name"]))
    return _cache["voices"]


async def usage() -> dict | None:
    """Free-plan character allowance, so the dashboard can show what's left."""
    if not settings.ELEVENLABS_API_KEY:
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            data = (await client.get(f"{API}/user/subscription", headers=_headers())).json()
    except (httpx.HTTPError, ValueError):
        return None
    return {"plan": data.get("tier"), "used": data.get("character_count"), "limit": data.get("character_limit")}


async def voice_for(user_id: str | None) -> str:
    """The user's chosen voice, or the default."""
    if user_id:
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, uuid.UUID(str(user_id)))
                if user and user.voice_id:
                    return user.voice_id
        except (ValueError, TypeError):
            pass
    return settings.ELEVENLABS_VOICE_ID


async def set_voice(user_id: str, voice_id: str) -> bool:
    if voice_id not in {v["voice_id"] for v in await list_voices()}:
        return False
    async with AsyncSessionLocal() as db:
        user = await db.get(User, uuid.UUID(user_id))
        if user is None:
            return False
        user.voice_id = voice_id
        await db.commit()
    return True
