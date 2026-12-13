"""Per-user preferences that personalise every task."""
import logging

from sqlalchemy import delete, select

from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import UserMemory

logger = logging.getLogger(__name__)

# Keys the planner and voice agent understand. Users can still store any key.
KNOWN_KEYS = ("name", "location", "preferred_time", "preferred_service", "phone", "notes")


async def save_preference(user_id: str, key: str, value: str) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UserMemory).where(UserMemory.user_id == user_id, UserMemory.key == key)
        )
        existing = result.scalar_one_or_none()
        if existing:
            existing.value = value
        else:
            db.add(UserMemory(user_id=user_id, key=key, value=value))
        await db.commit()
    logger.info("Saved preference %s for user %s", key, user_id)


async def get_all_preferences(user_id: str) -> dict[str, str]:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UserMemory).where(UserMemory.user_id == user_id))
        return {r.key: r.value for r in result.scalars().all()}


async def delete_preference(user_id: str, key: str) -> bool:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            delete(UserMemory).where(UserMemory.user_id == user_id, UserMemory.key == key)
        )
        await db.commit()
        return result.rowcount > 0


async def build_user_context(user_id: str | None) -> dict[str, str]:
    """Preferences with sensible defaults, for the planner and the voice agent."""
    prefs = await get_all_preferences(user_id) if user_id else {}
    context = {key: prefs.get(key, "") for key in KNOWN_KEYS}
    context["location"] = context["location"] or settings.DEFAULT_LOCATION
    context["preferred_time"] = context["preferred_time"] or "afternoon"
    return context


async def find_user_by_phone(phone: str) -> str | None:
    """User id whose saved phone number matches `phone` (digits only, last 10)."""
    digits = "".join(c for c in phone or "" if c.isdigit())[-10:]
    if len(digits) < 7:
        return None
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UserMemory).where(UserMemory.key == "phone"))
        for row in result.scalars().all():
            if "".join(c for c in row.value if c.isdigit())[-10:] == digits:
                return row.user_id
    return None
