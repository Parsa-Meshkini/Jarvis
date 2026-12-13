from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    **({} if _is_sqlite else {"pool_size": 10, "max_overflow": 20, "pool_pre_ping": True}),
)

AsyncSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# Additive patches for databases created by earlier versions of Jarvis
# (create_all never alters existing tables). Postgres only; idempotent.
_SCHEMA_PATCHES = [
    "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS user_id VARCHAR(100)",
    "CREATE INDEX IF NOT EXISTS ix_tasks_user_id ON tasks (user_id)",
    "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS goal VARCHAR(255)",
    "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS summary TEXT",
    "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS error TEXT",
    "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS plan JSON",
    "ALTER TABLE task_steps ADD COLUMN IF NOT EXISTS position INTEGER DEFAULT 0",
    "ALTER TABLE task_steps ADD COLUMN IF NOT EXISTS reason TEXT",
    "ALTER TABLE users ALTER COLUMN password DROP NOT NULL",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS google_refresh_token TEXT",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS voice_id VARCHAR(64)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS calendar_feed_token VARCHAR(64) UNIQUE",
    "ALTER TABLE bookings ADD COLUMN IF NOT EXISTS is_regular BOOLEAN DEFAULT TRUE",
    "ALTER TABLE bookings ADD COLUMN IF NOT EXISTS notes TEXT",
]


async def init_db() -> None:
    # Import models so they register on Base.metadata.
    import app.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "postgresql":
            for stmt in _SCHEMA_PATCHES:
                await conn.execute(text(stmt))


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
