"""ARQ worker: `arq app.workers.agent_worker.WorkerSettings`."""
from arq import cron
from arq.connections import RedisSettings

from app.core import heartbeat
from app.core.config import settings
from app.core.logging import setup_logging
from app.database import init_db
from app.services import audio_cache
from app.services.bookings import schedule_repeats
from app.services.briefing import run_due as run_due_briefings
from app.services.task_runner import fail_stale_tasks, run_scheduled_calls, run_task

setup_logging()


async def run_agent_task(ctx: dict, task_id: str, *_legacy_args) -> str:
    # Older API versions also passed the request text; it is read from the DB now.
    return await run_task(task_id)


async def repeat_bookings(ctx: dict) -> int:
    """Daily: prepare the next booking of each repeating series (it waits for the user's approval)."""
    task_ids = await schedule_repeats()
    for task_id in task_ids:
        await run_task(task_id)
    return len(task_ids)


async def morning_briefings(ctx: dict) -> int:
    """Every minute: phone anyone whose briefing time has come (opt-in, off by default)."""
    return len(await run_due_briefings())


async def clean_audio(ctx: dict) -> int:
    """Daily: delete cached call audio nobody has used in AUDIO_KEEP_DAYS."""
    return audio_cache.clean()


async def stuck_tasks(ctx: dict) -> int:
    """Every 5 minutes: fail tasks left mid-run by a restart, so they can be retried."""
    return await fail_stale_tasks()


async def scheduled_calls(ctx: dict) -> int:
    """Every minute: place approved calls that were waiting for calling hours."""
    return len(await run_scheduled_calls())


async def worker_heartbeat(ctx: dict) -> None:
    """Every minute: tell the API this worker is alive and taking tasks."""
    await heartbeat.beat()


async def startup(ctx: dict) -> None:
    await init_db()
    await heartbeat.beat()


class WorkerSettings:
    functions = [run_agent_task]
    cron_jobs = [
        cron(repeat_bookings, hour={14}, minute={0}, run_at_startup=True),  # 14:00 UTC ≈ 9am Toronto
        cron(worker_heartbeat, run_at_startup=True),  # each minute
        cron(scheduled_calls),  # each minute
        cron(morning_briefings),  # each minute; times are checked in settings.TIMEZONE
        cron(stuck_tasks, minute=set(range(0, 60, 5)), run_at_startup=True),
        cron(clean_audio, hour={8}, minute={30}, run_at_startup=True),  # 08:30 UTC, the quiet hours in Toronto
    ]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    max_jobs = 10
    job_timeout = 300
