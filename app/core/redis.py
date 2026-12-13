"""Shared async Redis client.

Redis is optional in development: callers should treat `get_redis()` returning
None as "not available" and fall back to in-process state.
"""
import logging

from redis.asyncio import Redis

from app.core.config import settings

logger = logging.getLogger(__name__)

_client: Redis | None = None
_available: bool | None = None


async def get_redis() -> Redis | None:
    global _client, _available
    if _available is False:
        return None
    if _client is None:
        _client = Redis.from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=2)
    if _available is None:
        try:
            await _client.ping()
            _available = True
        except Exception as exc:
            logger.warning("Redis unavailable at %s (%s) — using in-process state", settings.REDIS_URL, exc)
            _available = False
            return None
    return _client


async def close_redis() -> None:
    global _client, _available
    if _client is not None:
        await _client.aclose()
    _client, _available = None, None
