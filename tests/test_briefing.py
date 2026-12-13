"""Morning briefing call: opt-in settings, what Jarvis says, when it calls, and replies on the call."""
from datetime import datetime, timedelta

import pytest

import app.agents.planner as planner
import app.services.briefing as briefing
from app.core.config import settings
from app.services import bookings, voice_calls
from app.tools.timeparse import now, tz
from tests.conftest import make_user
from tests.test_tasks import BOOKING_PLAN
from tests.test_voice import signed, twilio_calls  # noqa: F401  (fixtures)

PHONE = "(416) 555-0123"


@pytest.fixture
def calendar(monkeypatch):
    """Events on the user's calendar today (an empty list means connected but free)."""
    events = []

    async def fake(params):
        return {"status": "success", "available": not events, "busy_slots": events}
    monkeypatch.setattr(briefing, "check_calendar", fake)
    return events


async def briefed_user(client, enabled=True, at="08:00"):
    user, headers = await make_user(client)
    await client.post("/memory", json={"key": "name", "value": "Ada Lovelace"}, headers=headers)
    await client.post("/memory", json={"key": "phone", "value": PHONE}, headers=headers)
    res = await client.put("/briefing", json={"enabled": enabled, "time": at}, headers=headers)
    assert res.status_code == 200, res.text
    return user, headers


def at(hour, minute=0, day=None):
    day = day or now().date()
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz())


# ── Settings ──────────────────────────────────────────────────────────────────

async def test_off_by_default_and_needs_a_phone(client):
    _, headers = await make_user(client)
    data = (await client.get("/briefing", headers=headers)).json()
    assert data["enabled"] is False and data["time"] == "08:00" and data["has_phone"] is False
    assert data["timezone"] == settings.TIMEZONE

    res = await client.put("/briefing", json={"enabled": True, "time": "07:30"}, headers=headers)
    assert res.status_code == 422 and "phone number" in res.json()["detail"]
    assert (await client.put("/briefing", json={"enabled": True, "time": "7:30am"}, headers=headers)).status_code == 422

    await client.post("/memory", json={"key": "phone", "value": PHONE}, headers=headers)
    data = (await client.put("/briefing", json={"enabled": True, "time": "07:30"}, headers=headers)).json()
    assert data == {**data, "enabled": True, "time": "07:30", "has_phone": True}
    assert (await client.put("/briefing", json={"enabled": False, "time": "07:30"}, headers=headers)).json()["enabled"] is False


def test_phone_numbers_are_dialled_in_e164():
    assert briefing.e164("(416) 555-0123") == "+14165550123"
    assert briefing.e164("1 416 555 0123") == "+14165550123"
    assert briefing.e164("+44 20 7946 0958") == "+442079460958"
    assert briefing.e164("555-0123") is None and briefing.e164(None) is None


# ── What Jarvis says ──────────────────────────────────────────────────────────

async def test_briefing_reads_bookings_calendar_and_approvals(client, calendar):
    user, headers = await briefed_user(client)
    today = now().date()
    await bookings.record_booking({"user_id": user["id"], "business_name": "Throne", "service": "haircut",
                                   "date": today.isoformat(), "booked_time": "3pm"}, calendar_event_id="e1")
    await bookings.record_booking({"user_id": user["id"], "business_name": "Pai", "kind": "reservation",
                                   "service": "table", "party_size": 4, "date": today.isoformat(),
                                   "booked_time": "7pm"}, calendar_event_id=None)
    await bookings.record_booking({"user_id": user["id"], "business_name": "Later Cuts", "service": "haircut",
                                   "date": (today + timedelta(days=3)).isoformat(), "booked_time": "1pm"},
                                  calendar_event_id=None)
    calendar += [
        {"title": "Standup", "start": at(9, 30).isoformat(), "end": at(10).isoformat()},
        {"title": "Haircut at Throne", "start": at(15).isoformat(), "end": at(16).isoformat()},  # Jarvis's own
    ]
    from app.database import AsyncSessionLocal
    from app.models import Task
    async with AsyncSessionLocal() as db:
        db.add(Task(user_id=user["id"], user_request="Book a dentist cleaning", status="awaiting_approval"))
        db.add(Task(user_id=user["id"], user_request="Book a haircut on Friday", status="scheduled"))
        await db.commit()

    script = (await client.get("/briefing/preview", headers=headers)).json()["script"]
    assert script.startswith(f"Good morning Ada, it's Jarvis with your briefing for {today:%A}, {today:%B} {today.day}.")
    assert "You have 2 bookings today: a haircut at Throne at 3pm and a table for 4 at Pai at 7pm." in script
    assert "On your calendar: Standup at 9:30am." in script and "Later Cuts" not in script
    assert "1 thing is waiting for your OK in the dashboard: Book a dentist cleaning." in script
    assert script.endswith("Once businesses open I'll make the call you approved: Book a haircut on Friday.")


async def test_briefing_reads_booking_notes(client, calendar):
    user, headers = await briefed_user(client)
    today = now().date()
    booking = await bookings.record_booking({"user_id": user["id"], "business_name": "Smile Dental",
                                             "service": "cleaning", "date": today.isoformat(), "booked_time": "10am"},
                                            calendar_event_id=None)
    await bookings.record_booking({"user_id": user["id"], "business_name": "Throne", "service": "haircut",
                                   "date": today.isoformat(), "booked_time": "3pm"}, calendar_event_id=None)
    await bookings.set_notes(user["id"], str(booking.id), "Bring your insurance card.")

    script = (await client.get("/briefing/preview", headers=headers)).json()["script"]
    assert "For Smile Dental, your note says: Bring your insurance card." in script
    assert "For Throne" not in script


async def test_quiet_day(client, calendar):
    _, headers = await briefed_user(client)
    script = (await client.get("/briefing/preview", headers=headers)).json()["script"]
    assert "Nothing's booked through me today." in script and "Your calendar is clear." in script
    assert "waiting for your OK" not in script and "you approved" not in script


async def test_no_calendar_means_no_calendar_line(client):
    _, headers = await briefed_user(client)
    script = (await client.get("/briefing/preview", headers=headers)).json()["script"]
    assert "calendar" not in script.lower()


# ── When it calls ─────────────────────────────────────────────────────────────

async def test_due_at_the_chosen_time_once_a_day(client):
    user, _ = await briefed_user(client, at="08:00")
    assert await briefing.due_users(at(7, 59)) == []
    assert await briefing.due_users(at(8, 0)) == [user["id"]]
    assert await briefing.due_users(at(8, 59)) == [user["id"]]    # worker was down at 8: still within the hour
    assert await briefing.due_users(at(9, 0)) == []              # too late, skip today

    results = await briefing.run_due(at(8, 1))
    assert [r["status"] for r in results] == ["simulated"]
    assert await briefing.due_users(at(8, 2)) == []              # once a day
    assert await briefing.due_users(at(8, 0, day=now().date() + timedelta(days=1))) == [user["id"]]


async def test_users_who_opted_out_are_never_called(client):
    await briefed_user(client, enabled=False)
    assert await briefing.due_users(at(8, 0)) == []
    assert await briefing.run_due(at(8, 0)) == []


async def test_simulated_briefing_shows_in_calls(client):
    _, headers = await briefed_user(client)
    await briefing.run_due(at(8, 0))
    call = (await client.get("/voice/calls", headers=headers)).json()["calls"][0]
    assert call["purpose"] == "briefing" and call["status"] == "ended" and "Simulated" in call["summary"]
    assert call["last_message"].startswith("Good morning Ada")


async def test_real_briefing_dials_the_users_phone(client, twilio_calls):  # noqa: F811
    _, headers = await briefed_user(client)
    results = await briefing.run_due(at(8, 0))
    assert results[0]["status"] == "calling"
    placed = twilio_calls.placed[0]
    assert placed["to"] == "+14165550123" and placed["from_"] == "+15550001111"
    assert placed["url"] == f"https://jarvis.example.test/voice/briefing?cid={results[0]['call_id']}"
    assert placed["time_limit"] == 600


def test_worker_runs_the_briefing_job():
    from app.workers.agent_worker import WorkerSettings
    job = next(j for j in WorkerSettings.cron_jobs if j.name == "cron:morning_briefings")
    assert job.hour is None and job.minute is None  # checked every minute


# ── On the call ───────────────────────────────────────────────────────────────

async def test_a_spoken_request_becomes_a_task_that_waits_for_approval(client, signed, twilio_calls,  # noqa: F811
                                                                       monkeypatch):
    async def plan(system, user, **_):
        return BOOKING_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)

    _, headers = await briefed_user(client)
    cid = (await briefing.run_due(at(8, 0)))[0]["call_id"]
    assert len(twilio_calls.placed) == 1

    opening = await signed(f"/voice/briefing?cid={cid}", {"CallSid": "CA42"})
    assert "Good morning Ada" in opening.text and "Want me to change anything?" in opening.text
    assert f"/voice/briefing-respond?cid={cid}" in opening.text

    res = await signed(f"/voice/briefing-respond?cid={cid}", {"SpeechResult": "Move my 3pm haircut to 5"})
    assert "I'm on it" in res.text and "wait for your OK" in res.text and "<Hangup" not in res.text

    tasks = (await client.get("/tasks", headers=headers)).json()
    assert tasks[0]["request"] == "Move my 3pm haircut to 5" and tasks[0]["status"] == "awaiting_approval"
    assert len(twilio_calls.placed) == 1  # nothing dialled without approval

    end = await signed(f"/voice/briefing-respond?cid={cid}", {"SpeechResult": "No thanks."})
    assert "<Hangup" in end.text and "have a great day" in end.text
    call = await voice_calls.get_call(cid)
    assert call["status"] == "ended" and call["summary"] == "Read your briefing. You asked for: “Move my 3pm haircut to 5”"
    assert call["task_ids"] == [tasks[0]["task_id"]]


async def test_silence_ends_the_briefing(client, signed):  # noqa: F811
    _, _ = await briefed_user(client)
    call = await voice_calls.create_call(user_id=None, purpose="briefing", briefing="Hi.", status="in-progress")
    path = f"/voice/briefing-respond?cid={call['call_id']}"
    assert "say no thanks" in (await signed(path, {"SpeechResult": ""})).text
    assert "<Hangup" in (await signed(path, {"SpeechResult": ""})).text
    assert (await voice_calls.get_call(call["call_id"]))["summary"] == "Read your briefing."


@pytest.mark.parametrize("heard, done", [
    ("No thanks", True), ("nope", True), ("That's all, bye!", True), ("I'm good, thank you", True),
    ("Nothing to change", True), ("No, that's it. Goodbye Jarvis", True),
    ("No, move my haircut to Friday instead", False), ("Cancel my dinner tonight", False),
    ("No, cancel my 3pm", False), ("Nothing, but book dinner. Bye", False),
])
def test_knows_when_there_is_nothing_to_change(heard, done):
    assert briefing.is_done(heard) is done
