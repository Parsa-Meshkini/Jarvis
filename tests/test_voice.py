from urllib.parse import urlencode

import pytest
from twilio.request_validator import RequestValidator

import app.api.voice as voice
from app.core.config import settings
from app.services import voice_calls
from tests.conftest import make_user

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
    """Scripted answers from the booking extractor, in order."""
    queue = []

    async def fake(system, user, **_):
        return queue.pop(0)
    monkeypatch.setattr(voice, "complete_json", fake)
    return queue


async def test_webhooks_reject_unsigned_requests(signed):
    res = await signed("/voice/incoming", {"CallSid": "CA1", "From": "+15550000000"}, sign=False)
    assert res.status_code == 403


async def test_webhooks_refuse_when_voice_unconfigured(client):
    assert (await client.post("/voice/incoming", data={"CallSid": "CA1"})).status_code == 503


async def test_booking_conversation_end_to_end(client, signed, extractor, monkeypatch):
    user, headers = await make_user(client)
    await client.post("/memory", json={"key": "name", "value": "Ada"}, headers=headers)
    await client.post("/memory", json={"key": "phone", "value": "+1 416 555 0123"}, headers=headers)

    finished = []

    async def fake_finish(task_id, **kwargs):
        finished.append((task_id, kwargs))
    monkeypatch.setattr(voice, "finish_call", fake_finish)

    call = await voice_calls.create_call(user_id=user["id"], task_id="task-1", business_name="Throne Barbershop",
                                         service="haircut", date="2026-12-15", time="afternoon",
                                         client_name="Ada", status="calling")
    cid = call["call_id"]

    opening = await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA9"})
    assert opening.status_code == 200
    assert "<Gather" in opening.text and f"/voice/booking-respond?cid={cid}" in opening.text
    assert "AI assistant calling on behalf of my client Ada" in opening.text
    assert "Tuesday, December 15" in opening.text

    extractor.append({"asked_for": "client_details", "update_state": {}})
    turn = await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "Sure, name and number?"})
    assert "It's for Ada. The number is +1 416 555 0123." in turn.text

    extractor.append({"asked_for": "availability", "update_state": {"business_offered_times": "2pm or 3:30pm"}})
    turn = await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "We have 2pm or 3:30pm"})
    assert "2pm works. Please book that for Ada." in turn.text
    assert (await voice_calls.get_call(cid))["booked_time"] == "2pm"

    extractor.append({"asked_for": "confirm", "update_state": {}})
    turn = await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "You're all set, see you then"})
    assert "<Hangup" in turn.text

    stored = await voice_calls.get_call(cid)
    assert stored["status"] == "booked"
    assert [t["role"] for t in stored["transcript"]] == ["assistant", "user", "assistant", "user", "assistant",
                                                          "user", "assistant"]
    task_id, outcome = finished[0]
    assert task_id == "task-1" and outcome["booked_time"] == "2pm"
    assert outcome["calendar_output"]["title"] == "Haircut at Throne Barbershop"
    assert outcome["calendar_output"]["start"].startswith("2026-12-15T14:00")

    # The dashboard sees it, other users don't.
    calls = (await client.get("/voice/calls", headers=headers)).json()["calls"]
    assert calls[0]["status"] == "booked" and calls[0]["booked_time"] == "2pm"
    detail = (await client.get(f"/voice/calls/{cid}", headers=headers)).json()
    assert len(detail["transcript"]) == 7
    _, bob = await make_user(client, name="Bob", email="bob@example.com")
    assert (await client.get(f"/voice/calls/{cid}", headers=bob)).status_code == 404
    assert (await client.get("/voice/calls", headers=bob)).json()["calls"] == []


async def test_business_with_no_availability_ends_call(client, signed, extractor, monkeypatch):
    finished = []

    async def fake_finish(task_id, **kwargs):
        finished.append(kwargs["message"])
    monkeypatch.setattr(voice, "finish_call", fake_finish)

    call = await voice_calls.create_call(business_name="Throne", service="haircut", date="tomorrow",
                                         time="afternoon", status="in-progress")
    extractor.append({"asked_for": "unavailable", "update_state": {}})
    res = await signed(f"/voice/booking-respond?cid={call['call_id']}", {"SpeechResult": "Sorry we're fully booked"})
    assert "<Hangup" in res.text
    assert (await voice_calls.get_call(call["call_id"]))["status"] == "unavailable"
    assert finished == ["Throne had no availability"]


async def test_silence_hangs_up_after_three_tries(signed, monkeypatch):
    async def fake_finish(*a, **k):
        pass
    monkeypatch.setattr(voice, "finish_call", fake_finish)
    call = await voice_calls.create_call(status="in-progress", date="tomorrow", time="afternoon", service="x")
    path = f"/voice/booking-respond?cid={call['call_id']}"
    assert "didn't catch that" in (await signed(path, {"SpeechResult": ""})).text
    assert "didn't catch that" in (await signed(path, {"SpeechResult": ""})).text
    assert "<Hangup" in (await signed(path, {"SpeechResult": ""})).text


async def test_status_callback_closes_unfinished_calls(signed, monkeypatch):
    finished = []

    async def fake_finish(task_id, **kwargs):
        finished.append(kwargs["message"])
    monkeypatch.setattr(voice, "finish_call", fake_finish)

    call = await voice_calls.create_call(status="calling", task_id="t")
    cid = call["call_id"]
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "ringing"})
    assert (await voice_calls.get_call(cid))["status"] == "ringing"
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "no-answer"})
    assert (await voice_calls.get_call(cid))["status"] == "no-answer"
    assert finished == ["Call no answer — nothing was booked"]

    booked = await voice_calls.create_call(status="booked")
    await signed(f"/voice/status-callback?cid={booked['call_id']}", {"CallStatus": "completed"})
    assert (await voice_calls.get_call(booked["call_id"]))["status"] == "booked"


async def test_expired_call_id_hangs_up(signed):
    res = await signed("/voice/booking-respond?cid=doesnotexist", {"SpeechResult": "hello"})
    assert "expired" in res.text and "<Hangup" in res.text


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

    bye = await signed(f"/voice/inbound-respond?cid={cid}", {"SpeechResult": "ok bye"})
    assert "<Hangup" in bye.text


@pytest.mark.parametrize("name", ["../../etc/passwd", "audio.mp3", "a" * 32 + ".wav", "%2e%2e"])
async def test_audio_rejects_unexpected_names(client, name):
    assert (await client.get(f"/voice/audio/{name}")).status_code == 404


async def test_audio_serves_generated_files(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDIO_DIR", str(tmp_path))
    name = "0123456789abcdef0123456789abcdef.mp3"
    (tmp_path / name).write_bytes(b"ID3")
    res = await client.get(f"/voice/audio/{name}")
    assert res.status_code == 200 and res.headers["content-type"] == "audio/mpeg"


def test_booking_reply_never_invents_a_name():
    reply, _, _ = voice.booking_reply({"asked_for": "client_name"}, {"client_name": ""}, "who's it for?")
    assert "Jarvis" in reply


async def test_real_call_completes_the_deferred_task(client, signed, extractor, monkeypatch):
    """Command → planner → Twilio call → webhook conversation → task updated in the DB."""
    import app.agents.planner as planner
    import twilio.rest

    from tests.test_tasks import BOOKING_PLAN
    from tests.test_tools import FakeTwilio

    async def plan(system, user, **_):
        return BOOKING_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setattr(settings, "TWILIO_PHONE_NUMBER", "+15550001111")
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    monkeypatch.setattr(twilio.rest, "Client", FakeTwilio)

    _, headers = await make_user(client)
    task_id = (await client.post("/command", json={"user_input": "book a haircut"}, headers=headers)).json()["task_id"]
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert [s["status"] for s in task["steps"]] == ["completed", "completed", "completed", "deferred"]
    assert task["summary"].endswith("Will be added to your calendar once the call confirms a time")
    cid = task["steps"][2]["output"]["call_id"]

    await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA123"})
    extractor.append({"asked_for": "availability", "update_state": {"business_offered_times": "3pm"}})
    await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "We can do 3pm"})
    extractor.append({"asked_for": "confirm", "update_state": {}})
    await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "Great, you're booked"})

    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    call_step, calendar_step = task["steps"][2], task["steps"][3]
    assert task["status"] == "completed"
    assert call_step["output"]["status"] == "booked" and call_step["output"]["booked_time"] == "3pm"
    assert calendar_step["status"] == "completed"
    assert "T15:00" in calendar_step["output"]["start"]
    assert task["summary"] == "Found Sample Barber Co. → Booked with Sample Barber Co. at 3pm"


async def test_offer_outside_window_is_pushed_back_once(client, signed, extractor, monkeypatch):
    """Asked for the afternoon, offered 6pm: ask once for the afternoon, then accept and flag it."""
    recorded = []

    async def fake_finish(task_id, **kwargs):
        recorded.append(kwargs["message"])

    async def busy_at_six(params):
        return {"available": False, "message": "1 event"}
    monkeypatch.setattr(voice, "finish_call", fake_finish)
    monkeypatch.setattr(voice, "check_calendar", busy_at_six)

    call = await voice_calls.create_call(business_name="Throne", service="haircut", date="2026-12-15",
                                         time="afternoon", client_name="Ada", status="in-progress")
    cid = call["call_id"]

    extractor.append({"asked_for": "availability", "update_state": {"business_offered_times": "6pm"}})
    first = await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "We have 6pm"})
    assert "anything between 12pm and 5pm" in first.text
    assert (await voice_calls.get_call(cid)).get("booked_time") is None

    extractor.append({"asked_for": "availability", "update_state": {"business_offered_times": "6pm"}})
    second = await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "Sorry, only 6pm"})
    assert "6pm works. Please book that for Ada." in second.text

    extractor.append({"asked_for": "confirm", "update_state": {}})
    await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": "You're booked"})
    assert recorded == ["Booked with Throne at 6pm (outside your preferred afternoon)"
                        " — this clashes with something on your calendar"]


def test_fits_window():
    assert voice.fits_window("2pm", "afternoon")
    assert voice.fits_window("5pm", "afternoon")
    assert not voice.fits_window("6pm", "afternoon")
    assert not voice.fits_window("9am", "afternoon")
    assert voice.fits_window("6pm", "")


async def test_trial_call_hung_up_before_jarvis_spoke(signed, monkeypatch):
    messages = []

    async def fake_finish(task_id, **kwargs):
        messages.append(kwargs["message"])
    monkeypatch.setattr(voice, "finish_call", fake_finish)

    call = await voice_calls.create_call(status="calling", task_id="t")
    await signed(f"/voice/status-callback?cid={call['call_id']}", {"CallStatus": "completed"})
    assert "press any key after the trial message" in messages[0]
