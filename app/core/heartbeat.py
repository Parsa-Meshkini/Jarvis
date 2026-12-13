"""The worker's heartbeat, so the API knows whether anything is taking queued tasks."""
import logging
from datetime import datetime, timezone

from app.core.redis import get_redis

logger = logging.getLogger(__name__)

KEY = "jarvis:worker:heartbeat"
# The worker beats every minute; this allows for one missed beat and a restart.
TTL_SECONDS = 150


async def beat() -> None:
    redis = await get_redis()
    if redis is not None:
        await redis.set(KEY, datetime.now(timezone.utc).isoformat(), ex=TTL_SECONDS)


async def worker_alive() -> bool | None:
    """True/False from the heartbeat, or None when there's no Redis to tell."""
    redis = await get_redis()
    if redis is None:
        return None
    try:
        return bool(await redis.exists(KEY))
    except Exception as exc:
        logger.warning("Could not read the worker heartbeat: %s", exc)
        return None
