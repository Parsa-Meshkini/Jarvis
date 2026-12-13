import app.agents.planner as planner
from app.services import voice_calls
from tests.conftest import make_user
from tests.test_voice import twilio_calls  # noqa: F401  (fixture)

BOOK = {"goal": "Book a haircut", "steps": [
    {"tool": "call_business", "reason": "Book it", "params": {
        "business_name": "Fade Bros", "phone_number": "+14165550100", "service": "haircut",
        "date": "2026-12-15", "time": "afternoon"}},
]}
QUOTE = {"goal": "Get quotes", "steps": [
    {"tool": "get_quotes", "reason": "Compare", "params": {
        "business_name": "Oil Place", "phone_number": "+14165550101", "service": "oil change",
        "question": "How much is an oil change?"}},
]}


def _plan(monkeypatch, plan):
    async def fake(system, user, **_):
        return plan
    monkeypatch.setattr(planner, "complete_json", fake)


async def _waiting(client, headers, text="book a haircut"):
    task_id = (await client.post("/command", json={"user_input": text}, headers=headers)).json()["task_id"]
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] == "awaiting_approval"
    return task_id, task["steps"][0]["output"]


async def _placed_call(twilio_calls):  # noqa: F811
    return await voice_calls.get_call(twilio_calls.placed[0]["url"].split("cid=")[1])


async def test_change_day_and_time_before_approving(client, twilio_calls, monkeypatch):  # noqa: F811
    _plan(monkeypatch, BOOK)
    _, headers = await make_user(client)
    task_id, card = await _waiting(client, headers)
    assert card["editable"] is True and card["date"] == "2026-12-15" and card["time"] == "afternoon"

    res = await client.post(f"/tasks/{task_id}/approve", json={"date": "2026-12-18", "time": "5pm"}, headers=headers)
    assert res.status_code == 202
    call = await _placed_call(twilio_calls)
    assert call["date"] == "2026-12-18" and call["time"] == "5pm" and call["time_changed"] is True


async def test_approving_without_changes_keeps_the_plan(client, twilio_calls, monkeypatch):  # noqa: F811
    _plan(monkeypatch, BOOK)
    _, headers = await make_user(client)
    task_id, _ = await _waiting(client, headers)
    await client.post(f"/tasks/{task_id}/approve", headers=headers)
    call = await _placed_call(twilio_calls)
    assert call["date"] == "2026-12-15" and call["time"] == "afternoon" and call["time_changed"] is False


async def test_a_date_jarvis_cant_read_is_rejected(client, twilio_calls, monkeypatch):  # noqa: F811
    _plan(monkeypatch, BOOK)
    _, headers = await make_user(client)
    task_id, _ = await _waiting(client, headers)
    res = await client.post(f"/tasks/{task_id}/approve", json={"date": "someday soon"}, headers=headers)
    assert res.status_code == 422 and "Could not understand the date" in res.json()["detail"]
    assert twilio_calls.placed == []
    assert (await client.get(f"/tasks/{task_id}", headers=headers)).json()["status"] == "awaiting_approval"


async def test_calls_without_a_time_ignore_changes(client, twilio_calls, monkeypatch):  # noqa: F811
    _plan(monkeypatch, QUOTE)
    _, headers = await make_user(client)
    task_id, card = await _waiting(client, headers, "quotes for an oil change")
    assert card["editable"] is False
    await client.post(f"/tasks/{task_id}/approve", json={"date": "2026-12-20", "time": "9am"}, headers=headers)
    call = await _placed_call(twilio_calls)
    assert call["date"] != "2026-12-20"
