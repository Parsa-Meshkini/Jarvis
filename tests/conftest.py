"""Test setup.

By default the suite runs against the docker-compose Postgres and Redis
(`docker compose up -d postgres redis`, plus a `jarvis_test` database).
Set JARVIS_TEST_LITE=1 to run on SQLite with no Redis, which exercises the
in-process fallbacks instead.

External services (OpenAI, Google, Twilio, ElevenLabs) are never called:
their keys are blanked here and individual tests mock them.
"""
import os

LITE = os.getenv("JARVIS_TEST_LITE") == "1"

os.environ.update({
    "DATABASE_URL": "sqlite+aiosqlite:///./.pytest_jarvis.db" if LITE
                    else os.getenv("TEST_DATABASE_URL", "postgresql+asyncpg://jarvis:jarvis@localhost:5432/jarvis_test"),
    "REDIS_URL": "redis://localhost:1" if LITE else os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15"),
    "SECRET_KEY": "test-secret-key-that-is-long-enough-for-hs256",
    "PUBLIC_URL": "https://jarvis.example.test",
    "FRONTEND_URL": "http://localhost:3000",
    "TIMEZONE": "America/Toronto",
    "DEBUG": "false",
    # Tests must not depend on the time of day; calling-hours tests set it themselves.
    "BUSINESS_CALL_HOURS": "",
})
for key in (
    "OPENAI_API_KEY", "GOOGLE_MAPS_API_KEY", "GOOGLE_CALENDAR_CREDENTIALS", "GOOGLE_CALENDAR_ID",
    "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN",
    "TWILIO_PHONE_NUMBER", "TEST_BUSINESS_PHONE", "ELEVENLABS_API_KEY", "NGROK_URL",
):
    os.environ[key] = ""

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import delete  # noqa: E402

import app.core.redis as redis_module  # noqa: E402
from app.core import ratelimit  # noqa: E402
from app.database import AsyncSessionLocal, Base, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import voice_calls  # noqa: E402


def pytest_collection_modifyitems(items):
    # One event loop for the whole run: the engine's pooled connections are bound to it.
    marker = pytest.mark.asyncio(loop_scope="session")
    for item in items:
        if pytest_asyncio.is_async_test(item):
            item.add_marker(marker, append=False)


@pytest.fixture(scope="session", autouse=True)
async def _schema():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await init_db()
    yield
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_state():
    async with AsyncSessionLocal() as db:
        for table in reversed(Base.metadata.sorted_tables):
            await db.execute(delete(table))
        await db.commit()
    redis_module._client, redis_module._available = None, None
    client = await redis_module.get_redis()
    if client is not None:
        await client.flushdb()
    voice_calls.reset_memory_store()
    ratelimit.reset_memory_store()
    yield


@pytest.fixture
async def client():
    app.state.arq = None  # run tasks in-process so tests can await them
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


async def make_user(client: httpx.AsyncClient, name="Ada Lovelace", email="ada@example.com", password="correct-horse"):
    res = await client.post("/auth/register", json={"name": name, "email": email, "password": password})
    assert res.status_code == 200, res.text
    data = res.json()
    return data["user"], {"Authorization": f"Bearer {data['token']}"}


@pytest.fixture
async def user(client):
    return await make_user(client)
