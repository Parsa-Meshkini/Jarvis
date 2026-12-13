import pytest

import app.agents.planner as planner
from app.services.llm_service import LLMError
from tests.conftest import make_user

BOOKING_PLAN = {
    "goal": "Book a haircut tomorrow afternoon",
    "steps": [
        {"tool": "search_places", "reason": "find a barber", "params": {"query": "barber", "location": "Toronto"}},
        {"tool": "check_calendar", "reason": "check free", "params": {"date": "tomorrow", "time_range": "afternoon"}},
        {"tool": "call_business", "reason": "book", "params": {"service": "haircut", "date": "tomorrow",
                                                               "time": "afternoon", "name": "<placeholder>"}},
        {"tool": "add_to_calendar", "reason": "save it", "params": {"title": "Haircut", "date": "tomorrow"}},
    ],
}


@pytest.fixture
def fake_llm(monkeypatch):
    """Replaces the planner's LLM call; records the prompts it was given."""
    calls = []

    def install(plan=None, error=None):
        async def fake(system, user, **_):
            calls.append({"system": system, "user": user})
            if error:
                raise error
            return plan
        monkeypatch.setattr(planner, "complete_json", fake)
        return calls

    return install


async def run_command(client, headers, text="Book me a haircut tomorrow afternoon"):
    res = await client.post("/command", json={"user_input": text}, headers=headers)
    assert res.status_code == 202, res.text
    # Background work finishes before ASGITransport returns, so the task is done.
    return (await client.get(f"/tasks/{res.json()['task_id']}", headers=headers)).json()


async def test_booking_runs_every_step_in_simulated_mode(client, user, fake_llm):
    fake_llm(BOOKING_PLAN)
    _, headers = user
    task = await run_command(client, headers)

    assert task["status"] == "completed"
    assert task["goal"] == "Book a haircut tomorrow afternoon"
    assert [s["tool"] for s in task["steps"]] == ["search_places", "check_calendar", "call_business", "add_to_calendar"]
    assert all(s["status"] == "completed" for s in task["steps"])

    search, calendar, call, add = (s["output"] for s in task["steps"])
    assert search["simulated"] and search["top_pick"]["name"] == "Sample Barber Co."
    assert calendar["available"] is True
    # The business found by search replaces the planner's placeholder.
    assert call["business"] == "Sample Barber Co." and call["simulated"]
    assert add["title"] == "Haircut at Sample Barber Co." and add["simulated"]
    assert task["summary"].startswith("Found Sample Barber Co.")


async def test_planner_gets_the_users_own_preferences(client, user, fake_llm):
    calls = fake_llm({"goal": "find coffee", "steps": [{"tool": "search_places", "params": {"query": "coffee"}}]})
    _, headers = user
    await client.post("/memory", json={"key": "location", "value": "Halifax, NS"}, headers=headers)
    task = await run_command(client, headers, "find me coffee")

    assert '"location": "Halifax, NS"' in calls[0]["user"]
    assert "Today is" in calls[0]["system"]
    # The plan gave no location, so the search falls back to the saved one.
    assert task["status"] == "completed"
    assert task["steps"][0]["output"]["location"] == "Halifax, NS"


async def test_llm_failure_marks_task_failed(client, user, fake_llm):
    fake_llm(error=LLMError("The AI service is rate limited, try again in a moment", rate_limited=True))
    _, headers = user
    task = await run_command(client, headers)
    assert task["status"] == "failed"
    assert "rate limited" in task["error"]
    assert task["steps"] == []


async def test_unsupported_request_fails_with_explanation(client, user, fake_llm):
    fake_llm({"goal": "Ordering groceries is not supported", "steps": []})
    _, headers = user
    task = await run_command(client, headers, "order groceries")
    assert task["status"] == "failed"
    assert "Ordering groceries is not supported" in task["error"]


async def test_unknown_tool_makes_task_partial(client, user, fake_llm):
    fake_llm({"goal": "x", "steps": [{"tool": "search_places", "params": {}}, {"tool": "send_email", "params": {}}]})
    _, headers = user
    task = await run_command(client, headers)
    assert task["status"] == "partial"
    assert task["steps"][1]["status"] == "failed"
    assert "Unknown tool" in task["steps"][1]["output"]["message"]


async def test_tasks_are_private_and_deletable(client, user, fake_llm):
    fake_llm({"goal": "x", "steps": [{"tool": "check_calendar", "params": {"date": "today"}}]})
    _, ada = user
    _, bob = await make_user(client, name="Bob", email="bob@example.com")
    task = await run_command(client, ada)

    assert (await client.get(f"/tasks/{task['task_id']}", headers=bob)).status_code == 404
    assert (await client.get("/tasks", headers=bob)).json() == []
    assert len((await client.get("/tasks", headers=ada)).json()) == 1

    assert (await client.delete(f"/tasks/{task['task_id']}", headers=bob)).status_code == 404
    assert (await client.delete(f"/tasks/{task['task_id']}", headers=ada)).status_code == 204
    assert (await client.get("/tasks", headers=ada)).json() == []


async def test_command_validation(client, user):
    _, headers = user
    assert (await client.post("/command", json={"user_input": "   "}, headers=headers)).status_code == 422
    assert (await client.post("/command", json={"user_input": "x" * 1001}, headers=headers)).status_code == 422
    assert (await client.post("/command", json={"user_input": "hi"})).status_code == 401


async def test_health_and_integrations(client, user):
    health = (await client.get("/health")).json()
    assert health["status"] == "ok" and health["database"] is True
    _, headers = user
    flags = (await client.get("/integrations", headers=headers)).json()
    assert flags == {"ai": False, "maps": False, "calendar": False, "calls": False,
                     "real_business_calls": False, "voice": False, "call_approval": True, "google_sign_in": False,
                     "webhook_signatures": True}
