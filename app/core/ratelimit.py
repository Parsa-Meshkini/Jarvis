"""Fixed-window rate limits.

Counters live in Redis so every API process shares them; without Redis they
fall back to an in-process dict, which is enough for a single dev server.
"""
import logging
import time

from fastapi import HTTPException

from app.core.redis import get_redis

logger = logging.getLogger(__name__)

_memory: dict[str, tuple[int, float]] = {}


def reset_memory_store() -> None:
    _memory.clear()


async def _hit(key: str, window: int) -> tuple[int, int]:
    """Count one request against `key`. Returns (count in window, seconds until reset)."""
    redis = await get_redis()
    if redis is not None:
        try:
            pipe = redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, window, nx=True)
            pipe.ttl(key)
            count, _, ttl = await pipe.execute()
            return int(count), max(int(ttl), 1)
        except Exception as exc:
            logger.warning("Rate limit check fell back to memory (%s)", exc)

    now = time.monotonic()
    count, reset_at = _memory.get(key, (0, now + window))
    if now >= reset_at:
        count, reset_at = 0, now + window
    count += 1
    _memory[key] = (count, reset_at)
    return count, max(int(reset_at - now), 1)


async def allow(scope: str, identity: str, limit: int, window: int) -> tuple[bool, int]:
    """Count one use. Returns (still within `limit`, seconds until the window resets)."""
    if limit <= 0:
        return True, 0
    count, retry_after = await _hit(f"ratelimit:{scope}:{identity}", window)
    if count > limit:
        logger.info("Rate limit hit: %s for %s", scope, identity)
        return False, retry_after
    return True, retry_after


async def enforce(scope: str, identity: str, limit: int, window: int, message: str) -> None:
    """Raise 429 once `identity` has used more than `limit` requests of `scope` in `window` seconds."""
    ok, retry_after = await allow(scope, identity, limit, window)
    if not ok:
        raise HTTPException(status_code=429, detail=message, headers={"Retry-After": str(retry_after)})


async def clear(scope: str, identity: str) -> None:
    """Forget the counter, e.g. after a successful login."""
    key = f"ratelimit:{scope}:{identity}"
    _memory.pop(key, None)
    redis = await get_redis()
    if redis is not None:
        try:
            await redis.delete(key)
        except Exception:
            pass


def client_ip(request) -> str:
    return request.client.host if request.client else "unknown"
