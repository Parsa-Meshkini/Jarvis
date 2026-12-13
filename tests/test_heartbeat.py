import pytest

from app.api import routes
from app.core import heartbeat
from app.core.redis import get_redis
from app.main import app
from app.workers import agent_worker
from tests.conftest import make_user


class FakeQueue:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, name, *args):
        self.jobs.append((name, *args))


@pytest.fixture
async def redis():
    client = await get_redis()
    if client is None:
        pytest.skip("needs Redis for the heartbeat")
    return client


@pytest.fixture
def queue(client, monkeypatch):
    ran = []

    async def run_here(task_id):
        ran.append(task_id)
    monkeypatch.setattr(routes, "run_task", run_here)
    fake = FakeQueue()
    app.state.arq = fake
    yield fake, ran
    app.state.arq = None


async def test_tasks_go_to_a_live_worker(client, redis, queue):
    fake, ran = queue
    await agent_worker.worker_heartbeat({})
    _, headers = await make_user(client)
    res = await client.post("/command", json={"user_input": "find coffee"}, headers=headers)
    assert fake.jobs == [("run_agent_task", res.json()["task_id"])] and ran == []
    assert (await client.get("/health")).json()["worker"] is True


async def test_tasks_run_in_the_api_when_the_worker_is_down(client, redis, queue):
    fake, ran = queue
    await redis.delete(heartbeat.KEY)
    _, headers = await make_user(client)
    res = await client.post("/command", json={"user_input": "find coffee"}, headers=headers)
    assert fake.jobs == [] and ran == [res.json()["task_id"]]
    assert (await client.get("/health")).json()["worker"] is False


async def test_heartbeat_expires(redis):
    await heartbeat.beat()
    assert 0 < await redis.ttl(heartbeat.KEY) <= heartbeat.TTL_SECONDS
    assert any(job.coroutine is agent_worker.worker_heartbeat for job in agent_worker.WorkerSettings.cron_jobs)


async def test_no_redis_means_unknown(client):
    if await get_redis() is not None:
        pytest.skip("checks the no-Redis case")
    assert await heartbeat.worker_alive() is None
    assert (await client.get("/health")).json()["worker"] is None
