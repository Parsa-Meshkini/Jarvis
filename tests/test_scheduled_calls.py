from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import app.agents.executor as executor
import app.agents.planner as planner
from app.core.config import settings
from app.services import task_runner
from app.tools import calling
from tests.conftest import make_user
from tests.test_voice import twilio_calls  # noqa: F401  (fixture)

PLAN = {"goal": "Book a haircut", "steps": [
    {"tool": "call_business", "reason": "Book it", "params": {
        "business_name": "Fade Bros", "phone_number": "+14165550100", "service": "haircut",
        "date": "2026-12-15", "time": "afternoon"}},
]}


@pytest.fixture
def clock(monkeypatch, twilio_calls):  # noqa: F811
    """Real business calls (no test number) with calling hours 8am-9pm and a settable time."""
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "")
    monkeypatch.setattr(settings, "ALLOW_REAL_BUSINESS_CALLS", True)
    monkeypatch.setattr(settings, "BUSINESS_CALL_HOURS", "08:00-21:00")

    async def plan(system, user, **_):
        return PLAN
    monkeypatch.setattr(planner, "complete_json", plan)

    state = {"now": datetime(2026, 12, 14, 1, 30, tzinfo=ZoneInfo("America/Toronto"))}

    def now():
        return state["now"]
    for module in (calling, executor, task_runner):
        monkeypatch.setattr(module, "now", now)

    def set_time(hour, minute=0):
        state["now"] = state["now"].replace(hour=hour, minute=minute)
    return set_time


async def _approved_task(client):
    _, headers = await make_user(client)
    task_id = (await client.post("/command", json={"user_input": "book a haircut"}, headers=headers)).json()["task_id"]
    assert (await client.get(f"/tasks/{task_id}", headers=headers)).json()["status"] == "awaiting_approval"
    await client.post(f"/tasks/{task_id}/approve", headers=headers)
    return task_id, headers


async def test_approved_late_night_call_waits_for_calling_hours(client, clock, twilio_calls):  # noqa: F811
    task_id, headers = await _approved_task(client)
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] == "scheduled" and twilio_calls.placed == []
    assert task["steps"][0]["status"] == "scheduled"
    assert task["steps"][0]["output"]["message"] == "Outside calling hours, Jarvis will call at 8am today"
    assert "8am today" in task["summary"]

    clock(7, 59)
    assert await task_runner.run_scheduled_calls() == [] and twilio_calls.placed == []

    clock(8, 0)
    assert await task_runner.run_scheduled_calls() == [task_id]
    assert twilio_calls.placed[0]["to"] == "+14165550100"
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] != "scheduled" and task["steps"][0]["output"]["status"] == "calling"
    # Nothing left to run.
    assert await task_runner.run_scheduled_calls() == []


async def test_after_calling_hours_it_waits_until_tomorrow(client, clock, twilio_calls):  # noqa: F811
    clock(22, 15)
    task_id, headers = await _approved_task(client)
    step = (await client.get(f"/tasks/{task_id}", headers=headers)).json()["steps"][0]
    assert step["output"]["message"].endswith("8am tomorrow")
    assert step["output"]["scheduled_for"].startswith("2026-12-15T08:00")


async def test_a_scheduled_call_can_be_cancelled(client, clock, twilio_calls):  # noqa: F811
    task_id, headers = await _approved_task(client)
    res = await client.post(f"/tasks/{task_id}/decline", headers=headers)
    assert res.status_code == 200
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] != "scheduled" and task["steps"][0]["status"] == "skipped"

    clock(9)
    assert await task_runner.run_scheduled_calls() == [] and twilio_calls.placed == []


async def test_during_calling_hours_approval_calls_right_away(client, clock, twilio_calls):  # noqa: F811
    clock(10)
    task_id, headers = await _approved_task(client)
    assert len(twilio_calls.placed) == 1
    assert (await client.get(f"/tasks/{task_id}", headers=headers)).json()["status"] != "scheduled"
