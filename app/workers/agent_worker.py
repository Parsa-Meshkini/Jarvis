"""ARQ worker: `arq app.workers.agent_worker.WorkerSettings`."""
from arq.connections import RedisSettings

from app.core.config import settings
from app.core.logging import setup_logging
from app.database import init_db
from app.services.task_runner import run_task

setup_logging()


async def run_agent_task(ctx: dict, task_id: str, *_legacy_args) -> str:
    # Older API versions also passed the request text; it is read from the DB now.
    return await run_task(task_id)


async def startup(ctx: dict) -> None:
    await init_db()


class WorkerSettings:
    functions = [run_agent_task]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    max_jobs = 10
    job_timeout = 300
