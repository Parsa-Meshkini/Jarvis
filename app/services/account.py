"""Export everything Jarvis keeps about a user, or delete it all."""
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Booking, ScreenRule, Task, User, UserMemory
from app.services import voice_calls

logger = logging.getLogger(__name__)

GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


async def export_data(user: User, db: AsyncSession) -> dict[str, Any]:
    user_id = str(user.id)
    tasks = (await db.execute(
        select(Task).options(selectinload(Task.steps)).where(Task.user_id == user_id).order_by(Task.created_at)
    )).scalars().all()
    bookings = (await db.execute(
        select(Booking).where(Booking.user_id == user_id).order_by(Booking.created_at)
    )).scalars().all()
    memory = (await db.execute(select(UserMemory).where(UserMemory.user_id == user_id))).scalars().all()
    rules = (await db.execute(select(ScreenRule).where(ScreenRule.user_id == user_id))).scalars().all()
    calls = await voice_calls.list_calls(user_id)
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "account": {**user.public(), "created_at": user.created_at.isoformat() + "Z"},
        "memory": {m.key: m.value for m in memory},
        "tasks": [{**t.to_dict(), "plan": t.plan, "steps": [s.to_dict() for s in t.steps]} for t in tasks],
        "bookings": [b.to_dict() for b in bookings],
        "screening_rules": [r.to_dict() for r in rules],
        "calls": [
            {k: c.get(k) for k in (
                "call_id", "direction", "purpose", "status", "business_name", "service",
                "date", "time", "booked_time", "created_at", "transcript",
            )}
            for c in calls
        ],
    }


async def _revoke_google(refresh_token: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(GOOGLE_REVOKE_URL, data={"token": refresh_token})
    except httpx.HTTPError as exc:
        logger.warning("Could not revoke Google access while deleting an account: %s", exc)


async def delete_account(user: User, db: AsyncSession) -> dict[str, int]:
    """Delete the user and everything tied to them. Calendar events Jarvis added stay in their calendar."""
    user_id = str(user.id)
    if user.google_refresh_token:
        await _revoke_google(user.google_refresh_token)

    counts = {"calls": await voice_calls.delete_user_calls(user_id)}
    # Load tasks so the ORM cascade removes their steps on every database.
    tasks = (await db.execute(
        select(Task).options(selectinload(Task.steps)).where(Task.user_id == user_id)
    )).scalars().all()
    for task in tasks:
        await db.delete(task)
    counts["tasks"] = len(tasks)
    for name, model in (("bookings", Booking), ("memory", UserMemory), ("screening_rules", ScreenRule)):
        counts[name] = (await db.execute(delete(model).where(model.user_id == user_id))).rowcount or 0
    await db.delete(user)
    await db.commit()
    logger.info("Deleted account %s (%s)", user_id, counts)
    return counts


async def get_user(claims: dict, db: AsyncSession) -> User | None:
    try:
        return await db.get(User, uuid.UUID(claims["sub"]))
    except (ValueError, KeyError):
        return None
