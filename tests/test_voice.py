from urllib.parse import urlencode

import pytest
import twilio.rest
from twilio.request_validator import RequestValidator

import app.agents.planner as planner
import app.api.voice as voice
import app.services.bill_flow as bill_flow
import app.services.call_flow as call_flow
import app.services.hold_flow as hold_flow
from app.core.config import settings
from app.core.redis import get_redis
from app.services import bookings, voice_calls
from tests.conftest import make_user
from tests.test_tasks import BOOKING_PLAN
from tests.test_tools import FakeTwilio

PUBLIC = "https://jarvis.example.test"


@pytest.fixture
def signed(monkeypatch, client):
    """POSTs a webhook signed the way Twilio signs it."""
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "twilio-token")
    validator = RequestValidator("twilio-token")

    async def post(path: str, form: dict, sign: bool = True):
        signature = validator.compute_signature(f"{PUBLIC}{path}", form) if sign else "bogus"
        return await client.post(path, content=urlencode(form), headers={
            "X-Twilio-Signature": signature, "Content-Type": "application/x-www-form-urlencoded"})

    return post


@pytest.fixture
def extractor(monkeypatch):
    """Scripted answers from the LLM classifiers used during calls, in order."""
    queue = []

    async def fake(system, user, **_):
        return queue.pop(0)
    monkeypatch.setattr(call_flow, "complete_json", fake)
    monkeypatch.setattr(hold_flow, "complete_json", fake)
    monkeypatch.setattr(bill_flow, "complete_json", fake)
    return queue


@pytest.fixture
def outcomes(monkeypatch):
    """Captures finish_call(task_id, step_position, outcome=..., calendar_output=...)."""
    seen = []

    async def fake(task_id, step_position=None, *, outcome, calendar_output=None):
        seen.append({"task_id": task_id, "position": step_position, **outcome, "calendar": calendar_output})
    monkeypatch.setattr(call_flow, "finish_call", fake)
    return seen


@pytest.fixture
def twilio_calls(monkeypatch):
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "twilio-token")
    monkeypatch.setattr(settings, "TWILIO_PHONE_NUMBER", "+15550001111")
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    monkeypatch.setattr(twilio.rest, "Client", FakeTwilio)
    FakeTwilio.placed, FakeTwilio.updated = [], []
    return FakeTwilio


async def say(signed, cid, text):
    return await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": text})


# ── Security ──────────────────────────────────────────────────────────────────

async def test_webhooks_reject_unsigned_requests(signed):
    res = await signed("/voice/incoming", {"CallSid": "CA1", "From": "+15550000000"}, sign=False)
    assert res.status_code == 403


async def test_webhooks_refuse_when_voice_unconfigured(client):
    assert (await client.post("/voice/incoming", data={"CallSid": "CA1"})).status_code == 503


# ── Booking ───────────────────────────────────────────────────────────────────

def turn(reply, outcome="continue", **extra):
    """A scripted reply from the call model."""
    return {"reply": reply, "outcome": outcome, **extra}


async def test_booking_conversation_records_the_booking(client, signed, extractor, outcomes, monkeypatch):
    sent = []

    async def capture(system, user, **_):
        sent.append(__import__("json").loads(user))
        return extractor.pop(0)
    monkeypatch.setattr(call_flow, "complete_json", capture)

    user, headers = await make_user(client)
    await client.post("/memory", json={"key": "phone", "value": "+1 416 555 0123"}, headers=headers)
    call = await voice_calls.create_call(user_id=user["id"], task_id="task-1", step_position=2, purpose="book",
                                         business_name="Throne Barbershop", business_phone="+14165550100",
                                         service="haircut", date="2026-12-15", time="afternoon",
                                         client_name="Ada", status="calling")
    cid = call["call_id"]

    opening = await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA9"})
    assert "<Gather" in opening.text and f"/voice/booking-respond?cid={cid}" in opening.text
    assert "calling for my client, Ada" in opening.text
    assert "book a haircut Tuesday, December 15, in the afternoon" in opening.text

    extractor.append(turn("Sure, it's for Ada, and the number is +1 416 555 0123."))
    assert "it's for Ada" in (await say(signed, cid, "Name and number?")).text
    facts = sent[0]["FACTS"]
    assert facts["goal"] == "Book a haircut on Tuesday, December 15, in the afternoon."
    assert facts["client_phone"] == "+1 416 555 0123" and facts["preferred_window"] == "12pm to 5pm"
    assert sent[0]["business_just_said"] == "Name and number?"

    extractor.append(turn("2pm would be perfect, could you put Ada down for that?", booked_time="2pm"))
    await say(signed, cid, "We have 2pm or 3:30pm")
    assert (await voice_calls.get_call(cid))["booked_time"] == "2pm"

    extractor.append(turn("Amazing, thank you so much, have a great day!", "booked"))
    assert "<Hangup" in (await say(signed, cid, "You're all set")).text

    stored = await voice_calls.get_call(cid)
    assert stored["status"] == "booked" and stored["finished"] is True and len(stored["transcript"]) == 7
    done = outcomes[0]
    assert done["task_id"] == "task-1" and done["position"] == 2
    assert done["status"] == "booked" and done["booked_time"] == "2pm"
    assert done["calendar"]["title"] == "Haircut at Throne Barbershop"
    assert done["calendar"]["start"].startswith("2026-12-15T14:00")

    upcoming = (await client.get("/bookings", headers=headers)).json()
    assert upcoming[0]["business"] == "Throne Barbershop" and upcoming[0]["time"] == "2pm"

    calls = (await client.get("/voice/calls", headers=headers)).json()["calls"]
    assert calls[0]["status"] == "booked" and calls[0]["purpose"] == "book"
    _, bob = await make_user(client, name="Bob", email="bob@example.com")
    assert (await client.get(f"/voice/calls/{cid}", headers=bob)).status_code == 404
    assert (await client.get("/bookings", headers=bob)).json() == []


async def test_haircut_with_a_party_size_is_still_a_haircut():
    """The planner once added party_size=1 to a haircut and Jarvis asked a barber for a table."""
    from app.tools.calling import describe, prepare
    call = await prepare("call_business", {"business_name": "High Altitude Barbershop", "service": "haircut",
                                           "party_size": 1, "date": "2026-12-15", "time": "evening"})
    assert call["kind"] == "appointment" and call["party_size"] is None
    assert describe(call) == "Call High Altitude Barbershop to book a haircut on Tue Dec 15, evening"
    assert "a haircut" in call_flow.opening(call) and "table" not in call_flow.opening(call)


async def test_outside_window_offer_is_pushed_back_once_even_if_the_model_accepts(signed, extractor, outcomes, monkeypatch):
    async def busy_at_six(params):
        return {"available": False}
    monkeypatch.setattr(call_flow, "check_calendar", busy_at_six)
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut",
                                         date="2026-12-15", time="afternoon", client_name="Ada", status="in-progress")
    cid = call["call_id"]

    extractor.append(turn("6pm works!", booked_time="6pm"))
    assert "anything between 12pm to 5pm" in (await say(signed, cid, "We have 6pm")).text
    assert (await voice_calls.get_call(cid)).get("booked_time") is None

    extractor.append(turn("No worries, 6pm it is then.", booked_time="6pm"))
    assert "6pm it is" in (await say(signed, cid, "Sorry, only 6pm")).text

    extractor.append(turn("Thanks so much, bye!", "booked"))
    await say(signed, cid, "You're booked")
    assert outcomes[0]["message"] == ("Booked with Throne at 6pm (outside your preferred afternoon)"
                                      ", this clashes with something on your calendar")


async def test_booked_slot_is_rechecked_when_the_time_was_changed_on_approval(signed, extractor, outcomes, monkeypatch):
    checked = []

    async def busy(params):
        checked.append(params["time_range"])
        return {"available": False}
    monkeypatch.setattr(call_flow, "check_calendar", busy)
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut", date="2026-12-15",
                                         time="5pm", time_changed=True, client_name="Ada", status="in-progress")
    extractor.append(turn("5pm is perfect.", booked_time="5pm"))
    await say(signed, call["call_id"], "We have 5pm")
    extractor.append(turn("Thanks so much, bye!", "booked"))
    await say(signed, call["call_id"], "You're booked")
    assert checked == ["5pm"]
    assert outcomes[0]["message"] == "Booked with Throne at 5pm, this clashes with something on your calendar"


async def test_no_recheck_when_nothing_changed(signed, extractor, outcomes, monkeypatch):
    async def never(params):
        raise AssertionError("the calendar was already checked for this window")
    monkeypatch.setattr(call_flow, "check_calendar", never)
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut", date="2026-12-15",
                                         time="afternoon", client_name="Ada", status="in-progress")
    extractor.append(turn("3pm is great.", booked_time="3pm"))
    await say(signed, call["call_id"], "We have 3pm")
    extractor.append(turn("Thanks so much, bye!", "booked"))
    await say(signed, call["call_id"], "You're booked")
    assert outcomes[0]["message"] == "Booked with Throne at 3pm"


async def test_model_asking_for_the_window_itself_is_not_repeated(signed, extractor):
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut",
                                         date="2026-12-15", time="afternoon", status="in-progress")
    cid = call["call_id"]
    extractor.append(turn("Hmm, anything earlier in the afternoon?", asked_for_preferred_window=True))
    await say(signed, cid, "We have 6pm")
    extractor.append(turn("Okay, 6pm works then.", booked_time="6pm"))
    assert "6pm works then" in (await say(signed, cid, "Only 6pm, sorry")).text
    assert (await voice_calls.get_call(cid))["booked_time"] == "6pm"


async def test_never_books_without_a_time(signed, extractor, outcomes):
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut",
                                         date="2026-12-15", time="afternoon", status="in-progress")
    extractor.append(turn("Great, see you then!", "booked"))
    res = await say(signed, call["call_id"], "Okay you're booked")
    assert "what time is that for" in res.text and "<Hangup" not in res.text
    assert outcomes == []


async def test_reservation_asks_for_a_table(signed):
    call = await voice_calls.create_call(purpose="book", kind="reservation", party_size=4, service="table",
                                         business_name="Pai", date="2026-12-15", time="7pm", notes="a booth please",
                                         status="calling")
    res = await signed(f"/voice/outbound?cid={call['call_id']}", {"CallSid": "CA1"})
    assert "reserve a table for 4 Tuesday, December 15, around 7pm. a booth please." in res.text


def test_dates_are_spoken_like_a_person(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(call_flow, "now", lambda: datetime(2026, 12, 12, 18, tzinfo=ZoneInfo("America/Toronto")))
    assert call_flow.spoken_date("2026-12-12") == "today"
    assert call_flow.spoken_date("2026-12-13") == "tomorrow"
    assert call_flow.spoken_date("2026-12-18") == "Friday, December 18"


async def test_wrong_kind_of_business_moves_on(signed, extractor, outcomes, twilio_calls):
    call = await voice_calls.create_call(
        purpose="book", business_name="Throne", service="haircut", date="2026-12-15", time="afternoon",
        status="in-progress", attempt=1,
        alternatives=[{"name": "Legacy Cuts", "phone_number": "+14165550199", "address": "2 King St"},
                      {"name": "Third Place", "phone_number": "+14165550111", "address": "3 King St"}])
    extractor.append(turn("Oh, my mistake, sorry for the trouble, have a good one!", "wrong_business"))
    assert "<Hangup" in (await say(signed, call["call_id"], "This is a bakery")).text

    assert outcomes == [] and len(twilio_calls.placed) == 1
    retry = await voice_calls.get_call(twilio_calls.placed[0]["url"].split("cid=")[1])
    assert retry["business_name"] == "Legacy Cuts" and retry["attempt"] == 2
    assert [a["name"] for a in retry["alternatives"]] == ["Third Place"]


async def test_gives_up_when_no_alternatives_left(signed, extractor, outcomes):
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut",
                                         date="tomorrow", time="afternoon", status="in-progress")
    extractor.append(turn("No problem, thanks anyway!", "unavailable"))
    await say(signed, call["call_id"], "We're closed")
    assert outcomes[0]["status"] == "not_booked" and outcomes[0]["message"] == "Throne had no availability"


async def test_model_failure_asks_them_to_repeat(signed, monkeypatch):
    from app.services.llm_service import LLMError

    async def broken(*a, **k):
        raise LLMError("down")
    monkeypatch.setattr(call_flow, "complete_json", broken)
    call = await voice_calls.create_call(purpose="book", business_name="X", service="x", status="in-progress")
    assert "could you say it again" in (await say(signed, call["call_id"], "Hello?")).text


async def test_silence_hangs_up_after_three_tries(signed, outcomes):
    call = await voice_calls.create_call(purpose="book", business_name="X", status="in-progress",
                                         date="tomorrow", time="afternoon", service="x")
    path = f"/voice/booking-respond?cid={call['call_id']}"
    assert "didn't catch that" in (await signed(path, {"SpeechResult": ""})).text
    assert "didn't catch that" in (await signed(path, {"SpeechResult": ""})).text
    assert "<Hangup" in (await signed(path, {"SpeechResult": ""})).text
    assert outcomes[0]["message"] == "X didn't answer"


async def test_status_callback_closes_unfinished_calls(signed, outcomes):
    call = await voice_calls.create_call(status="calling", task_id="t", business_name="Throne", purpose="book")
    cid = call["call_id"]
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "ringing"})
    assert (await voice_calls.get_call(cid))["status"] == "ringing"
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "no-answer"})
    assert (await voice_calls.get_call(cid))["status"] == "no-answer"
    assert outcomes[0]["message"] == "Throne didn't answer"

    booked = await voice_calls.create_call(status="booked", business_name="Throne")
    await signed(f"/voice/status-callback?cid={booked['call_id']}", {"CallStatus": "completed"})
    assert (await voice_calls.get_call(booked["call_id"]))["status"] == "booked"
    assert len(outcomes) == 1


async def test_trial_call_hung_up_before_jarvis_spoke(signed, outcomes):
    call = await voice_calls.create_call(status="calling", task_id="t", business_name="Throne", purpose="book")
    await signed(f"/voice/status-callback?cid={call['call_id']}", {"CallStatus": "completed"})
    assert "press any key after the trial message" in outcomes[0]["message"]


async def test_expired_call_id_hangs_up(signed):
    res = await say(signed, "doesnotexist", "hello")
    assert "expired" in res.text and "<Hangup" in res.text


# ── Questions, cancelling, rescheduling ───────────────────────────────────────

async def test_inquiry_call_reports_the_answer(signed, extractor, outcomes):
    call = await voice_calls.create_call(purpose="inquire", business_name="Shoppers", question="are you open Sunday?",
                                         client_name="Ada", status="calling", task_id="t", step_position=1)
    cid = call["call_id"]
    assert "quick question, are you open Sunday?" in (await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA1"})).text
    extractor.append(turn("Oh, I'm calling for my client Ada, just wondering if you're open Sunday?"))
    assert "for my client Ada" in (await say(signed, cid, "Who is this?")).text
    extractor.append(turn("Perfect, thank you so much!", "answered", answer="Yes, 10am to 6pm on Sundays"))
    assert "<Hangup" in (await say(signed, cid, "We're open 10 to 6 on Sunday")).text
    assert outcomes[0]["status"] == "answered"
    assert outcomes[0]["message"] == "Shoppers: “Yes, 10am to 6pm on Sundays”"


async def _booking(user_id: str):
    return await bookings.record_booking({
        "user_id": user_id, "business_name": "Throne", "business_phone": "+14165550100", "service": "haircut",
        "date": "2026-12-20", "booked_time": "2pm"}, calendar_event_id=None)


async def test_cancel_call_cancels_the_booking(client, signed, extractor, outcomes):
    user, headers = await make_user(client)
    booking = await _booking(user["id"])
    call = await voice_calls.create_call(purpose="cancel", booking_id=str(booking.id), user_id=user["id"],
                                         business_name="Throne", service="haircut", original_date="2026-12-20",
                                         original_time="2pm", status="calling")
    cid = call["call_id"]
    assert "cancel a haircut that's booked for Sunday, December 20 at 2pm" in (
        await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA1"})).text
    extractor.append(turn("Thanks so much, have a good one!", "cancelled"))
    assert "<Hangup" in (await say(signed, cid, "Okay, that's cancelled")).text
    assert outcomes[0]["status"] == "cancelled"
    assert (await client.get("/bookings", headers=headers)).json() == []


async def test_reschedule_call_moves_the_booking(client, signed, extractor, outcomes):
    user, headers = await make_user(client)
    booking = await _booking(user["id"])
    call = await voice_calls.create_call(purpose="reschedule", booking_id=str(booking.id), user_id=user["id"],
                                         business_name="Throne", service="haircut", original_date="2026-12-20",
                                         original_time="2pm", date="2026-12-22", time="morning", status="calling")
    cid = call["call_id"]
    assert "we'd like to move it. Do you have anything Tuesday, December 22, in the morning?" in (
        await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA1"})).text
    extractor.append(turn("10am is great, thank you!", booked_time="10am"))
    await say(signed, cid, "We can do 10am")
    extractor.append(turn("Perfect, thanks, bye!", "booked"))
    await say(signed, cid, "Done, see you then")
    assert outcomes[0]["message"] == "Moved your haircut to Tuesday, December 22 at 10am"
    moved = (await client.get("/bookings", headers=headers)).json()[0]
    assert moved["date"] == "2026-12-22" and moved["time"] == "10am"


# ── Approval, end to end ──────────────────────────────────────────────────────

async def test_full_flow_with_approval_then_cancel_from_upcoming(client, signed, extractor, twilio_calls, monkeypatch):
    async def plan(system, user, **_):
        return BOOKING_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)

    _, headers = await make_user(client)
    task_id = (await client.post("/command", json={"user_input": "book a haircut"}, headers=headers)).json()["task_id"]
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()

    # Nothing is dialled until the user approves.
    assert task["status"] == "awaiting_approval" and twilio_calls.placed == []
    assert [s["status"] for s in task["steps"]] == ["completed", "completed", "awaiting_approval", "pending"]
    card = task["steps"][2]["output"]
    assert card["message"].startswith("Call Sample Barber Co. to book a haircut on")
    assert card["dialing"] == "your test number"

    assert (await client.post(f"/tasks/{task_id}/approve", headers=headers)).status_code == 202
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert len(twilio_calls.placed) == 1
    assert [s["status"] for s in task["steps"]] == ["completed", "completed", "completed", "deferred"]
    cid = task["steps"][2]["output"]["call_id"]

    await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA123"})
    extractor.append(turn("3pm is perfect, thanks!", booked_time="3pm"))
    await say(signed, cid, "We can do 3pm")
    extractor.append(turn("Wonderful, bye!", "booked"))
    await say(signed, cid, "Great, you're booked")

    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] == "completed"
    assert task["steps"][2]["output"]["status"] == "booked"
    assert task["steps"][3]["status"] == "completed" and "T15:00" in task["steps"][3]["output"]["start"]
    assert task["summary"] == ("Found Sample Barber Co. → You're free → Booked with Sample Barber Co. at 3pm"
                               " → Added to calendar")

    # Cancel it from the Upcoming list: also needs approval, then a call.
    booking = (await client.get("/bookings", headers=headers)).json()[0]
    cancel_id = (await client.post(f"/bookings/{booking['booking_id']}/cancel", headers=headers)).json()["task_id"]
    cancel = (await client.get(f"/tasks/{cancel_id}", headers=headers)).json()
    assert cancel["status"] == "awaiting_approval"
    assert cancel["steps"][0]["output"]["message"].startswith("Call Sample Barber Co. to cancel your haircut")

    await client.post(f"/tasks/{cancel_id}/approve", headers=headers)
    cancel_cid = (await client.get(f"/tasks/{cancel_id}", headers=headers)).json()["steps"][0]["output"]["call_id"]
    extractor.append(turn("Thanks so much!", "cancelled"))
    await say(signed, cancel_cid, "No problem, it's cancelled")
    assert (await client.get(f"/tasks/{cancel_id}", headers=headers)).json()["status"] == "completed"
    assert (await client.get("/bookings", headers=headers)).json() == []


async def test_declining_skips_the_call(client, twilio_calls, monkeypatch):
    async def plan(system, user, **_):
        return BOOKING_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)
    _, headers = await make_user(client)
    task_id = (await client.post("/command", json={"user_input": "book"}, headers=headers)).json()["task_id"]
    assert (await client.post(f"/tasks/{task_id}/decline", headers=headers)).status_code == 200
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] == "partial" and twilio_calls.placed == []
    assert [s["status"] for s in task["steps"]] == ["completed", "completed", "skipped", "skipped"]
    assert (await client.post(f"/tasks/{task_id}/approve", headers=headers)).status_code == 409


async def test_repeat_bookings_are_prepared_for_approval(client, twilio_calls):
    from datetime import date

    from app.services.task_runner import run_task

    user, headers = await make_user(client)
    await bookings.record_booking({"user_id": user["id"], "business_name": "Throne", "business_phone": "+14165550100",
                                   "service": "haircut", "date": "2026-12-15", "booked_time": "2pm",
                                   "repeat_every_weeks": 4}, calendar_event_id=None)
    assert await bookings.schedule_repeats(today=date(2027, 1, 1)) == []      # not due yet
    task_ids = await bookings.schedule_repeats(today=date(2027, 1, 6))        # a week before Jan 12
    assert len(task_ids) == 1
    assert await bookings.schedule_repeats(today=date(2027, 1, 7)) == []      # only once

    await run_task(task_ids[0])
    task = (await client.get(f"/tasks/{task_ids[0]}", headers=headers)).json()
    assert task["status"] == "awaiting_approval"
    assert task["steps"][1]["output"]["message"] == "Call Throne to book a haircut on Tue Jan 12, 2pm"


async def test_stop_repeating_ends_the_series(client):
    from datetime import date

    user, headers = await make_user(client)
    first = await bookings.record_booking({"user_id": user["id"], "business_name": "Throne", "service": "haircut",
                                           "date": "2026-12-15", "booked_time": "2pm", "repeat_every_weeks": 4},
                                          calendar_event_id=None)
    # The next one in the series was already booked.
    second = await bookings.record_booking({"user_id": user["id"], "business_name": "Throne", "service": "haircut",
                                            "date": "2027-01-12", "booked_time": "2pm", "repeat_every_weeks": 4,
                                            "series_id": first.series_id}, calendar_event_id=None)
    other = await bookings.record_booking({"user_id": user["id"], "business_name": "Smile Dental", "service": "cleaning",
                                           "date": "2026-12-20", "booked_time": "10am", "repeat_every_weeks": 26},
                                          calendar_event_id=None)

    res = await client.post(f"/bookings/{second.id}/stop-repeating", headers=headers)
    assert res.status_code == 200 and res.json()["repeat_every_weeks"] is None
    for booking in (first, second):
        assert (await bookings.get_booking(user["id"], str(booking.id))).repeat_every_weeks is None
    assert (await bookings.get_booking(user["id"], str(other.id))).repeat_every_weeks == 26
    # Nothing more is prepared for the stopped series.
    assert await bookings.schedule_repeats(today=date(2027, 2, 3)) == []


async def test_stop_repeating_only_your_own_bookings(client):
    ada, _ = await make_user(client)
    _, grace = await make_user(client, email="grace@example.com")
    booking = await bookings.record_booking({"user_id": ada["id"], "business_name": "Throne", "service": "haircut",
                                             "date": "2026-12-15", "booked_time": "2pm", "repeat_every_weeks": 4},
                                            calendar_event_id=None)
    assert (await client.post(f"/bookings/{booking.id}/stop-repeating", headers=grace)).status_code == 404
    assert (await client.post("/bookings/not-a-booking/stop-repeating", headers=grace)).status_code == 404


async def test_make_an_existing_booking_repeat(client):
    from datetime import date

    user, headers = await make_user(client)
    booking = await bookings.record_booking({"user_id": user["id"], "business_name": "Throne", "service": "haircut",
                                             "date": "2026-12-15", "booked_time": "2pm"}, calendar_event_id=None)
    assert await bookings.schedule_repeats(today=date(2027, 1, 6)) == []

    res = await client.post(f"/bookings/{booking.id}/repeat", json={"every_weeks": 4}, headers=headers)
    assert res.status_code == 200 and res.json()["repeat_every_weeks"] == 4
    assert len(await bookings.schedule_repeats(today=date(2027, 1, 6))) == 1   # Jan 12 is a week away
    # Changing the interval of a running series doesn't prepare the next one twice.
    await client.post(f"/bookings/{booking.id}/repeat", json={"every_weeks": 4}, headers=headers)
    assert await bookings.schedule_repeats(today=date(2027, 1, 7)) == []

    # Stop, then start again.
    await client.post(f"/bookings/{booking.id}/stop-repeating", headers=headers)
    assert (await bookings.get_booking(user["id"], str(booking.id))).repeat_every_weeks is None


async def test_repeat_needs_a_sensible_interval_and_your_own_booking(client):
    ada, ada_headers = await make_user(client)
    _, grace = await make_user(client, email="grace@example.com")
    booking = await bookings.record_booking({"user_id": ada["id"], "business_name": "Throne", "service": "haircut",
                                             "date": "2026-12-15", "booked_time": "2pm"}, calendar_event_id=None)
    for weeks in (0, 53):
        res = await client.post(f"/bookings/{booking.id}/repeat", json={"every_weeks": weeks}, headers=ada_headers)
        assert res.status_code == 422
    assert (await client.post(f"/bookings/{booking.id}/repeat", json={"every_weeks": 4}, headers=grace)).status_code == 404


# ── Inbound, audio, helpers ───────────────────────────────────────────────────

async def test_inbound_call_recognises_user_by_phone(client, signed, monkeypatch):
    user, headers = await make_user(client)
    await client.post("/memory", json={"key": "name", "value": "Ada"}, headers=headers)
    await client.post("/memory", json={"key": "phone", "value": "(416) 555-0123"}, headers=headers)

    seen = []

    async def fake_chat(messages, **_):
        seen.append(messages)
        return "Sure, I can help with **that**."
    monkeypatch.setattr(voice, "complete_chat", fake_chat)

    res = await signed("/voice/incoming", {"CallSid": "CA5", "From": "+14165550123"})
    assert "Hi Ada, it's Jarvis" in res.text
    cid = res.text.split("cid=")[1].split('"')[0]
    reply = await signed(f"/voice/inbound-respond?cid={cid}", {"SpeechResult": "What's on tomorrow?"})
    assert "Sure, I can help with that." in reply.text
    assert "The caller is Ada" in seen[0][0]["content"]
    assert "<Hangup" in (await signed(f"/voice/inbound-respond?cid={cid}", {"SpeechResult": "ok bye"})).text


@pytest.mark.parametrize("name", ["../../etc/passwd", "audio.mp3", "a" * 32 + ".wav", "%2e%2e"])
async def test_audio_rejects_unexpected_names(client, name):
    assert (await client.get(f"/voice/audio/{name}")).status_code == 404


async def test_audio_serves_generated_files(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDIO_DIR", str(tmp_path))
    name = "0123456789abcdef0123456789abcdef.mp3"
    (tmp_path / name).write_bytes(b"ID3")
    res = await client.get(f"/voice/audio/{name}")
    assert res.status_code == 200 and res.headers["content-type"] == "audio/mpeg"


def test_fits_window():
    assert call_flow.fits_window("2pm", "afternoon")
    assert call_flow.fits_window("5pm", "afternoon")
    assert not call_flow.fits_window("6pm", "afternoon")
    assert not call_flow.fits_window("9am", "afternoon")
    assert call_flow.fits_window("6pm", "")


async def test_accepting_a_time_does_not_end_the_call_before_they_confirm(signed, extractor, outcomes):
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut",
                                         date="2026-12-15", time="evening", status="in-progress")
    cid = call["call_id"]
    extractor.append(turn("Perfect, let's go with 6:30!", "booked", booked_time="6:30pm"))
    res = await say(signed, cid, "We have 6:30 or 7")
    assert "<Hangup" not in res.text and outcomes == []
    extractor.append(turn("Wonderful, thank you, bye!", "booked"))
    assert "<Hangup" in (await say(signed, cid, "Okay, you're booked for 6:30")).text
    assert outcomes[0]["booked_time"] == "6:30pm"


async def test_takes_the_offered_time_instead_of_giving_up(signed, extractor, outcomes):
    """Real call: 6pm was offered, nothing in the window, and Jarvis hung up calling them fully booked."""
    call = await voice_calls.create_call(purpose="book", business_name="High Altitude", service="haircut",
                                         date="2026-12-15", time="afternoon", client_name="PARSA", status="in-progress")
    cid = call["call_id"]
    assert "calling for my client, Parsa" in (await signed(f"/voice/outbound?cid={cid}", {"CallSid": "C"})).text

    extractor.append(turn("Hmm, anything between 12 and 5?", asked_for_preferred_window=True))
    await say(signed, cid, "We have availability at 6:00 p.m. tomorrow.")
    assert (await voice_calls.get_call(cid))["offered_times"] == ["6pm"]

    extractor.append(turn("Thanks anyway, sounds like you're fully booked!", "unavailable"))
    res = await say(signed, cid, "No, there is nothing available within that time range.")
    assert "6pm works, then" in res.text and "<Hangup" not in res.text and outcomes == []
    assert (await voice_calls.get_call(cid))["booked_time"] == "6pm"

    extractor.append(turn("Perfect, thanks so much!", "booked"))
    await say(signed, cid, "Okay, you're booked for 6.")
    assert outcomes[0]["status"] == "booked" and "outside your preferred afternoon" in outcomes[0]["message"]


# ── Quotes and voices ─────────────────────────────────────────────────────────

QUOTE_PLAN = {"goal": "Compare oil change prices", "steps": [
    {"tool": "search_places", "params": {"query": "oil change"}},
    {"tool": "get_quotes", "params": {"service": "oil change", "count": 3,
                                      "question": "how much is a synthetic oil change, and when's your next opening?"}},
]}


async def test_quotes_call_each_place_then_compare(client, signed, extractor, twilio_calls, monkeypatch):
    import app.tools.search_tool as search_tool

    async def plan(system, user, **_):
        return QUOTE_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)

    async def three_places(params):
        results = [{"name": n, "phone_number": f"+1416555010{i}", "address": f"{i} King St"}
                   for i, n in enumerate(["Speedy Lube", "Tire Town", "Quick Fix"])]
        return {"status": "success", "results": results, "top_pick": results[0]}
    monkeypatch.setitem(__import__("app.agents.executor", fromlist=["TOOLS"]).TOOLS, "search_places", three_places)

    _, headers = await make_user(client)
    task_id = (await client.post("/command", json={"user_input": "oil change quotes"}, headers=headers)).json()["task_id"]
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    card = task["steps"][1]["output"]
    assert task["status"] == "awaiting_approval"
    assert card["message"] == ("Call Speedy Lube, Tire Town and Quick Fix one after another and ask: "
                               "“how much is a synthetic oil change, and when's your next opening?”")

    await client.post(f"/tasks/{task_id}/approve", headers=headers)
    answers = [("$89, and tomorrow at 9", "$89", "tomorrow 9am"), None, ("It's $65, we can do today", "$65", "today")]
    for i, answer in enumerate(answers):
        cid = twilio_calls.placed[i]["url"].split("cid=")[1]
        opening = await signed(f"/voice/outbound?cid={cid}", {"CallSid": f"CA{i}"})
        assert "quick question, how much is a synthetic oil change" in opening.text
        if answer is None:  # this place doesn't pick up; Jarvis moves on
            await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "no-answer"})
            continue
        extractor.append(turn("Perfect, thanks so much!", "answered", answer=answer[0], price=answer[1], earliest=answer[2]))
        await say(signed, cid, answer[0])

    assert len(twilio_calls.placed) == 3
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    out = task["steps"][1]["output"]
    assert task["status"] == "completed" and out["status"] == "quoted"
    assert [(q["business"], q["status"], q.get("price")) for q in out["quotes"]] == [
        ("Speedy Lube", "quoted", "$89"), ("Tire Town", "no_quote", None), ("Quick Fix", "quoted", "$65")]
    assert out["message"] == "Got 2 quotes, cheapest: Quick Fix ($65)"

    # Book with the cheapest: a normal booking that still asks for approval.
    res = await client.post(f"/tasks/{task_id}/quotes/2/book", json={"date": "2026-12-15", "time": "10am"}, headers=headers)
    booking = (await client.get(f"/tasks/{res.json()['task_id']}", headers=headers)).json()
    assert booking["status"] == "awaiting_approval"
    assert booking["steps"][1]["output"]["message"] == "Call Quick Fix to book an oil change on Tue Dec 15, 10am"
    assert (await client.post(f"/tasks/{task_id}/quotes/1/book", json={"date": "x", "time": "y"},
                              headers=headers)).status_code == 404


# ── Stock checks ──────────────────────────────────────────────────────────────

STOCK_PLAN = {"goal": "Find a PS5 in stock nearby", "steps": [
    {"tool": "search_places", "params": {"query": "electronics store"}},
    {"tool": "check_stock", "params": {"item": "a PS5", "count": 3}},
]}


async def test_stock_check_calls_each_store_then_lists_who_has_it(client, signed, extractor, twilio_calls,
                                                                  monkeypatch):
    import app.agents.executor as executor

    async def plan(system, user, **_):
        return STOCK_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)

    async def three_stores(params):
        results = [{"name": n, "phone_number": f"+1416555020{i}", "address": f"{i} Yonge St"}
                   for i, n in enumerate(["Best Buy", "Walmart", "EB Games"])]
        return {"status": "success", "results": results, "top_pick": results[0]}
    monkeypatch.setitem(executor.TOOLS, "search_places", three_stores)

    _, headers = await make_user(client)
    task_id = (await client.post("/command", json={"user_input": "who has a PS5 in stock?"},
                                 headers=headers)).json()["task_id"]
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] == "awaiting_approval" and twilio_calls.placed == []
    assert task["steps"][1]["output"]["message"] == (
        "Call Best Buy, Walmart and EB Games one after another to check if they have a PS5 in stock")

    await client.post(f"/tasks/{task_id}/approve", headers=headers)

    # Best Buy: sold out, Jarvis hangs up straight away.
    cid = twilio_calls.placed[0]["url"].split("cid=")[1]
    opening = await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA0"})
    assert "quick question, do you have a PS5 in stock?" in opening.text
    extractor.append(turn("Ah, okay, no worries.", answer="Sold out until next week", in_stock=False))
    assert "<Hangup" in (await say(signed, cid, "Nope, sold out until next week.")).text

    # Walmart doesn't pick up; the check carries on.
    cid = twilio_calls.placed[1]["url"].split("cid=")[1]
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "no-answer"})
    progress = (await client.get(f"/tasks/{task_id}", headers=headers)).json()["steps"][1]["output"]
    assert [s["business"] for s in progress["stores"]] == ["Best Buy", "Walmart"]
    assert progress["message"] == "Checked 2 of 3, now calling EB Games"

    # EB Games has it: Jarvis gets the price, then whether they'd hold one, then wraps up.
    cid = twilio_calls.placed[2]["url"].split("cid=")[1]
    await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA2"})
    extractor.append(turn("Great, and could you hold one for pickup?", in_stock="yes", price="$649"))
    assert "<Hangup" not in (await say(signed, cid, "Yep, we've got two, they're 649.")).text
    extractor.append(turn("Want me to put one aside under your client's name?", can_hold=True,
                          answer="Two left at $649, can hold one until 9pm"))
    res = await say(signed, cid, "Sure, we can hold one until 9pm.")
    assert "<Hangup" in res.text and "put one aside" not in res.text

    assert len(twilio_calls.placed) == 3
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    out = task["steps"][1]["output"]
    assert task["status"] == "completed" and out["status"] == "checked" and out["item"] == "a PS5"
    assert [(s["business"], s["status"], s["in_stock"], s.get("price"), s.get("can_hold")) for s in out["stores"]] == [
        ("EB Games", "checked", True, "$649", True),
        ("Walmart", "no_answer", None, None, None),
        ("Best Buy", "checked", False, None, None),
    ]
    assert out["message"] == "In stock at 1 of 3 stores: EB Games ($649)"


async def test_stock_check_counts_even_if_the_call_drops(signed, monkeypatch):
    recorded = []

    async def fake_next(call, final_status, reason):
        recorded.append((final_status, call.get("in_stock")))
    monkeypatch.setattr(call_flow, "_next_quote", fake_next)
    call = await voice_calls.create_call(purpose="stock", item="a PS5", business_name="X", status="in-progress",
                                         in_stock=False, question="do you have a PS5 in stock?")
    await signed(f"/voice/status-callback?cid={call['call_id']}", {"CallStatus": "completed"})
    assert recorded == [("answered", False)]


async def test_stock_check_store_that_cant_help_moves_on(signed, extractor, monkeypatch):
    recorded = []

    async def fake_next(call, final_status, reason):
        recorded.append((final_status, reason))
    monkeypatch.setattr(call_flow, "_next_quote", fake_next)
    call = await voice_calls.create_call(purpose="stock", item="a PS5", business_name="Pet Valu", status="in-progress",
                                         question="do you have a PS5 in stock?")
    extractor.append(turn("Oh, sorry to bother you, bye!", "wrong_business"))
    assert "<Hangup" in (await say(signed, call["call_id"], "This is a pet store.")).text
    assert recorded == [("unavailable", "Pet Valu couldn't help")]


@pytest.mark.parametrize("value, expected", [
    (True, True), ("yes", True), ("In stock", True), (False, False), ("no", False), ("sold out", False),
    (None, None), ("maybe", None), ("", None),
])
def test_yes_no(value, expected):
    assert call_flow.yes_no(value) is expected


def test_stock_summary_and_order():
    stores = [{"business": "A", "in_stock": False}, {"business": "B", "in_stock": None},
              {"business": "C", "in_stock": True, "price": "$10"}, {"business": "D", "in_stock": True}]
    assert [s["business"] for s in call_flow.sort_stores(stores)] == ["C", "D", "B", "A"]
    assert call_flow.stock_summary(stores, "a PS5") == "In stock at 2 of 4 stores: C ($10), D"
    assert call_flow.stock_summary(stores[:2], "a PS5") == "Nobody had a PS5 in stock"
    assert call_flow.stock_summary(stores[1:2], "a PS5") == "Couldn't find out who has a PS5 in stock"


def test_price_value():
    assert call_flow.price_value("$65") == 65
    assert call_flow.price_value("$40–60") == 40
    assert call_flow.price_value("about 1,200 dollars") == 1200
    assert call_flow.price_value("depends") is None


async def test_choosing_a_voice(client, monkeypatch):
    from app.services import voices
    available = [{"voice_id": "v-sarah", "name": "Sarah"}, {"voice_id": "v-eric", "name": "Eric"}]

    async def fake_list():
        return available

    async def fake_usage():
        return {"plan": "free", "used": 530, "limit": 10000}
    monkeypatch.setattr(voices, "list_voices", fake_list)
    monkeypatch.setattr(voices, "usage", fake_usage)

    user, headers = await make_user(client)
    data = (await client.get("/voices", headers=headers)).json()
    assert data["voices"] == available and data["usage"]["limit"] == 10000
    assert (await client.put("/voices/selected", json={"voice_id": "nope"}, headers=headers)).status_code == 422
    assert (await client.put("/voices/selected", json={"voice_id": "v-sarah"}, headers=headers)).status_code == 200
    assert await voices.voice_for(user["id"]) == "v-sarah"
    assert (await client.get("/auth/me", headers=headers)).json()["voice_id"] == "v-sarah"


async def test_calls_speak_in_the_chosen_voice(client, signed, monkeypatch):
    import app.api.voice as voice_api
    spoken = []

    async def fake_eleven(text, public_url, voice_id):
        spoken.append(voice_id)
        return None
    monkeypatch.setattr(voice_api, "_elevenlabs_url", fake_eleven)
    call = await voice_calls.create_call(purpose="book", business_name="X", service="haircut", voice="v-sarah",
                                         date="2026-12-15", time="afternoon", status="calling")
    await signed(f"/voice/outbound?cid={call['call_id']}", {"CallSid": "C"})
    assert spoken == ["v-sarah"]


# ── From real calls that dragged on ───────────────────────────────────────────

async def test_quote_wraps_up_once_price_and_time_are_known(signed, extractor, monkeypatch):
    """Real call: Jarvis got $100 / Monday 3pm, then drifted into booking and looped on 'is that all set?'."""
    recorded = []

    async def fake_next(call, final_status, reason):
        recorded.append((final_status, call.get("price"), call.get("earliest")))
    monkeypatch.setattr(call_flow, "_next_quote", fake_next)

    call = await voice_calls.create_call(purpose="quote", business_name="King & Strachan", status="in-progress",
                                         question="what's the price and earliest availability for an oil change?")
    cid = call["call_id"]
    extractor.append(turn("Got it, and what's the price?", earliest="Monday at 3pm"))
    assert "<Hangup" not in (await say(signed, cid, "The earliest is Monday, 3pm.")).text
    extractor.append(turn("Thanks! Can I go ahead and book that for Monday?", price="$100"))
    res = await say(signed, cid, "It's going to be 100 bucks.")
    assert "<Hangup" in res.text and "book" not in res.text.lower()
    assert recorded == [("answered", "$100", "Monday at 3pm")]


async def test_quote_counts_even_if_the_call_drops(signed, monkeypatch):
    recorded = []

    async def fake_next(call, final_status, reason):
        recorded.append(final_status)
    monkeypatch.setattr(call_flow, "_next_quote", fake_next)
    call = await voice_calls.create_call(purpose="quote", business_name="X", status="in-progress", price="$300",
                                         question="price?")
    await signed(f"/voice/status-callback?cid={call['call_id']}", {"CallStatus": "completed"})
    assert recorded == ["answered"]


async def test_their_goodbye_ends_the_call(signed, extractor, outcomes):
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut", date="2026-12-15",
                                         time="afternoon", status="in-progress", booked_time="2pm")
    extractor.append(turn("Just to confirm, that's 2pm on Tuesday?"))
    res = await say(signed, call["call_id"], "Thank you. Bye.")
    assert "<Hangup" in res.text and "confirm" not in res.text
    assert outcomes[0]["status"] == "booked"


async def test_goodbye_without_a_booking_ends_without_one(signed, extractor, outcomes):
    call = await voice_calls.create_call(purpose="book", business_name="Throne", service="haircut", date="2026-12-15",
                                         time="afternoon", status="in-progress")
    extractor.append(turn("Okay, thanks anyway, have a great day!"))
    assert "<Hangup" in (await say(signed, call["call_id"], "We can't help, sorry.")).text
    assert outcomes[0]["status"] == "not_booked"


def test_facts_use_the_real_date_and_no_invented_one():
    facts = call_flow._facts({"purpose": "quote", "question": "price?", "business_name": "X"}, "")
    assert "date" not in facts and facts["today"]


async def test_call_history_is_kept_for_configured_days(monkeypatch):
    redis = await get_redis()
    if redis is None:
        pytest.skip("needs Redis for TTLs")
    monkeypatch.setattr(settings, "CALL_HISTORY_DAYS", 7)
    booking = await voice_calls.create_call(user_id="u1", purpose="booking")
    screened = await voice_calls.create_call(user_id="u1", purpose="screen")

    week = 7 * 24 * 3600
    assert week - 60 < await redis.ttl(f"call:{booking['call_id']}") <= week
    # Screened-call messages never drop below 30 days.
    assert await redis.ttl(f"call:{screened['call_id']}") > 29 * 24 * 3600
    assert await redis.ttl("calls:user:u1") > 29 * 24 * 3600


# ── Hanging up from the dashboard ─────────────────────────────────────────────

async def test_hang_up_ends_the_call_and_does_not_try_the_next_place(client, signed, outcomes, twilio_calls):
    user, headers = await make_user(client)
    call = await voice_calls.create_call(
        user_id=user["id"], purpose="book", business_name="Throne", service="haircut", status="in-progress",
        call_sid="CA777", task_id="t1", step_position=1, attempt=1,
        alternatives=[{"name": "Legacy Cuts", "phone_number": "+14165550199"}])

    res = await client.post(f"/voice/calls/{call['call_id']}/hangup", headers=headers)
    assert res.status_code == 200
    assert res.json()["status"] == "stopped" and res.json()["active"] is False
    assert twilio_calls.updated == [{"sid": "CA777", "status": "completed"}]
    assert outcomes[0]["status"] == "stopped" and "You hung up the call with Throne" in outcomes[0]["message"]

    # Twilio then reports the call completed: nothing else happens.
    await signed(f"/voice/status-callback?cid={call['call_id']}", {"CallStatus": "completed"})
    assert twilio_calls.placed == []
    assert len(outcomes) == 1
    assert (await client.post(f"/voice/calls/{call['call_id']}/hangup", headers=headers)).status_code == 409


async def test_hang_up_keeps_stock_results_so_far(client, outcomes, twilio_calls):
    user, headers = await make_user(client)
    call = await voice_calls.create_call(
        user_id=user["id"], purpose="stock", business_name="Store B", item="PS5", status="in-progress",
        call_sid="CA8", task_id="t1", step_position=1,
        quotes=[{"business": "Store A", "status": "answered", "in_stock": True}],
        quote_queue=[{"name": "Store C"}])
    assert (await client.post(f"/voice/calls/{call['call_id']}/hangup", headers=headers)).status_code == 200
    assert outcomes[0]["stores"][0]["business"] == "Store A"
    assert twilio_calls.placed == []


async def test_hang_up_only_your_own_live_calls(client):
    ada, ada_headers = await make_user(client)
    _, grace_headers = await make_user(client, email="grace@example.com")
    live = await voice_calls.create_call(user_id=ada["id"], business_name="Throne", status="in-progress")
    done = await voice_calls.create_call(user_id=ada["id"], business_name="Throne", status="ended")
    assert (await client.post(f"/voice/calls/{live['call_id']}/hangup", headers=grace_headers)).status_code == 404
    assert (await client.post(f"/voice/calls/{done['call_id']}/hangup", headers=ada_headers)).status_code == 409
    assert (await client.post("/voice/calls/nope/hangup", headers=ada_headers)).status_code == 404


async def test_hang_up_a_simulated_call(client, outcomes):
    user, headers = await make_user(client)
    call = await voice_calls.create_call(user_id=user["id"], business_name="Throne", status="calling", task_id="t1")
    res = await client.post(f"/voice/calls/{call['call_id']}/hangup", headers=headers)
    assert res.status_code == 200 and outcomes[0]["status"] == "stopped"
