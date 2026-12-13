import logging
from contextlib import asynccontextmanager

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.api.auth import router as auth_router
from app.api.routes import router
from app.api.voice import router as voice_router
from app.core import heartbeat
from app.core.config import settings
from app.core.logging import setup_logging
from app.core.redis import close_redis, get_redis
from app.database import engine, init_db

setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    settings.jwt_secret  # warn early if SECRET_KEY is missing
    try:
        app.state.arq = await create_pool(RedisSettings.from_dsn(settings.REDIS_URL), retry=1)
    except Exception as exc:
        logger.warning("Task queue unavailable (%s), tasks will run inside the API process", exc)
        app.state.arq = None
    yield
    if app.state.arq is not None:
        await app.state.arq.aclose()
    await close_redis()
    await engine.dispose()


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)

# ngrok terminates TLS; trust its forwarded headers so request URLs are https.
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # The calendar feed URL is a secret; never send it on as a Referer.
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


app.include_router(router)
app.include_router(auth_router)
app.include_router(voice_router)


@app.get("/", tags=["meta"])
async def root():
    return {"message": f"{settings.APP_NAME} is running", "docs": "/docs"}


@app.get("/health", tags=["meta"])
async def health():
    database = redis = False
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        database = True
    except Exception as exc:
        logger.error("Health check: database unreachable: %s", exc)
    try:
        client = await get_redis()
        redis = bool(client and await client.ping())
    except Exception:
        redis = False
    # None when there's no Redis to carry a heartbeat (tasks then run in the API).
    worker = await heartbeat.worker_alive() if redis else None
    return {"status": "ok" if database else "degraded", "app": settings.APP_NAME,
            "database": database, "redis": redis, "worker": worker}
