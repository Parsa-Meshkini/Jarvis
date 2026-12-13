"""Hold for me: phone menus, waiting on hold, spotting a person and the warm transfer."""
from datetime import datetime, timedelta, timezone

import app.agents.planner as planner
from app.core.config import settings
from app.services import hold_flow, voice_calls
from app.tools import calling
from tests.conftest import make_user
from tests.test_voice import extractor, outcomes, signed, twilio_calls  # noqa: F401  (fixtures)

HOLD_PLAN = {"goal": "Get a person at Rogers support", "steps": [
    {"tool": "hold_for_me", "params": {"business_name": "Rogers", "phone_number": "+18887643771",
                                       "reason": "my internet keeps dropping"}},
]}


async def hold_call(**fields):
    defaults = {"purpose": "hold", "business_name": "Rogers", "business_phone": "+18887643771", "client_name": "Ada",
                "reason": "my internet keeps dropping", "user_phone": "+14165550123", "status": "calling",
                "task_id": "t1", "step_position": 0, "call_sid": "CA-company"}
    return await voice_calls.create_call(**{**defaults, **fields})


async def line(signed, cid, text=""):
    return await signed(f"/voice/hold-respond?cid={cid}", {"SpeechResult": text})


def ago(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


# ── Menus ─────────────────────────────────────────────────────────────────────

async def test_listens_first_then_works_through_the_menu(signed, extractor):
    cid = (await hold_call())["call_id"]
    res = await signed(f"/voice/outbound?cid={cid}", {"CallSid": "CA-company"})
    assert 'input="dtmf speech"' in res.text and f"/voice/hold-respond?cid={cid}" in res.text
    assert "<Say" not in res.text and "<Play" not in res.text  # no talking over the menu
    assert (await voice_calls.get_call(cid))["status"] == "in-menu"

    extractor.append({"heard": "menu", "press": "2", "say": None})
    res = await line(signed, cid, "For sales press 1. For technical support press 2.")
    assert '<Play digits="w2"' in res.text and "<Gather" in res.text

    extractor.append({"heard": "menu", "press": None, "say": "internet"})
    res = await line(signed, cid, "In a few words, tell me what you're calling about.")
    assert "internet" in res.text and "<Gather" in res.text

    stored = await voice_calls.get_call(cid)
    assert stored["status"] == "in-menu" and stored["menu_steps"] == 2
    assert [t["content"] for t in stored["transcript"]] == [
        "For sales press 1. For technical support press 2.", "(pressed 2)",
        "In a few words, tell me what you're calling about.", "internet"]


async def test_menu_digits_are_sanitised(signed, extractor):
    cid = (await hold_call(status="in-menu", answered_at=ago(1)))["call_id"]
    extractor.append({"heard": "menu", "press": "press 0 <Hangup/>", "say": None})
    res = await line(signed, cid, "To speak to an agent, press 0.")
    assert '<Play digits="w0"' in res.text and "<Hangup" not in res.text


async def test_gives_up_on_a_menu_loop(signed, extractor, outcomes, monkeypatch):
    monkeypatch.setattr(settings, "MAX_MENU_STEPS", 2)
    cid = (await hold_call(status="in-menu", answered_at=ago(1), menu_steps=2))["call_id"]
    extractor.append({"heard": "menu", "press": "9", "say": None})
    assert "<Hangup" in (await line(signed, cid, "Sorry, that's not a valid option. Press 9 to repeat.")).text
    assert outcomes[0]["status"] == "failed" and outcomes[0]["message"] == "Got stuck in Rogers's phone menu"


# ── Hold ──────────────────────────────────────────────────────────────────────

async def test_silence_hold_messages_and_repeats_never_reach_the_model(signed, extractor):
    cid = (await hold_call(status="in-menu", answered_at=ago(1)))["call_id"]

    res = await line(signed, cid, "")  # hold music
    assert 'timeout="15"' in res.text
    call = await voice_calls.get_call(cid)
    assert call["status"] == "on-hold" and call["hold_started_at"]
    started = call["hold_started_at"]

    await line(signed, cid, "Your call is important to us. Please stay on the line.")
    extractor.append({"heard": "hold", "press": None, "say": None})
    await line(signed, cid, "Switch to Rogers Infinite and save.")
    await line(signed, cid, "Switch to Rogers Infinite and save!")  # the ad again
    assert extractor == []  # only the first ad was classified

    call = await voice_calls.get_call(cid)
    assert call["status"] == "on-hold" and call["hold_started_at"] == started
    assert [t["content"] for t in call["transcript"]] == [
        "Your call is important to us. Please stay on the line.", "Switch to Rogers Infinite and save."]


async def test_hold_time_is_capped(signed, outcomes):
    cid = (await hold_call(status="on-hold", answered_at=ago(settings.MAX_HOLD_MINUTES + 1)))["call_id"]
    res = await line(signed, cid, "")
    assert "<Hangup" in res.text
    assert (await voice_calls.get_call(cid))["status"] == "hold-timeout"
    assert outcomes[0] == {**outcomes[0], "status": "failed",
                           "message": "Gave up after 30 minutes on hold with Rogers"}


async def test_closed_line_hangs_up(signed, extractor, outcomes):
    cid = (await hold_call(status="in-menu", answered_at=ago(1)))["call_id"]
    extractor.append({"heard": "closed", "press": None, "say": None})
    assert "<Hangup" in (await line(signed, cid, "Our offices are currently closed.")).text
    assert outcomes[0]["message"] == "Rogers is closed or nobody was taking calls"


async def test_twilio_status_updates_do_not_overwrite_the_hold_phase(signed):
    cid = (await hold_call(status="on-hold", answered_at=ago(3)))["call_id"]
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "in-progress"})
    assert (await voice_calls.get_call(cid))["status"] == "on-hold"


# ── Spotting a person ─────────────────────────────────────────────────────────

async def test_a_recording_that_offers_help_is_not_a_person(signed, extractor):
    cid = (await hold_call(status="in-menu", answered_at=ago(1)))["call_id"]
    extractor.append({"heard": "human", "press": "0", "say": None})
    res = await line(signed, cid, "Hi, how can I help you today? You can say billing, or press 0.")
    assert '<Play digits="w0"' in res.text and "Conference" not in res.text
    assert (await voice_calls.get_call(cid))["status"] == "in-menu"


async def test_an_unclear_hello_is_checked_before_transferring(signed, extractor, twilio_calls):
    cid = (await hold_call(status="on-hold", answered_at=ago(4)))["call_id"]
    extractor.append({"heard": "human", "press": None, "say": None})
    res = await line(signed, cid, "Hello?")
    assert "am I speaking with a real person?" in res.text and "Conference" not in res.text
    assert (await voice_calls.get_call(cid))["status"] == "human-check"
    assert twilio_calls.placed == []

    # A recording doesn't answer; the question is just followed by more hold.
    await line(signed, cid, "")
    assert (await voice_calls.get_call(cid))["status"] == "on-hold"

    extractor.append({"heard": "human", "press": None, "say": None})
    await line(signed, cid, "Hi there?")
    extractor.append({"heard": "hold", "press": None, "say": None})
    res = await line(signed, cid, "Yes, I'm here, sorry about the wait.")
    assert "connecting you to them now" in res.text and "<Conference" in res.text
    assert (await voice_calls.get_call(cid))["status"] == "transferring"
    assert twilio_calls.placed[0]["to"] == "+14165550123"


async def test_warm_transfer_connects_the_user(client, signed, extractor, outcomes, twilio_calls):
    cid = (await hold_call(status="on-hold", answered_at=ago(12), hold_started_at=ago(11)))["call_id"]

    extractor.append({"heard": "human", "press": None, "say": None})
    res = await line(signed, cid, "Thanks for calling Rogers, this is Sam, how can I help?")
    assert "Please hold one moment, I'm connecting you to them now." in res.text
    assert 'startConferenceOnEnter="false"' in res.text and f"jarvis-hold-{cid}" in res.text

    user_leg = twilio_calls.placed[0]
    assert user_leg["to"] == "+14165550123" and user_leg["url"].endswith(f"/voice/hold-connect?cid={cid}")
    assert user_leg["status_callback"].endswith(f"/voice/hold-user-status?cid={cid}")
    assert user_leg["time_limit"] == settings.MAX_CONNECTED_MINUTES * 60

    res = await signed(f"/voice/hold-connect?cid={cid}", {"CallSid": "CA-user"})
    assert "A person from Rogers is on the line for you. Press 1" in res.text and 'numDigits="1"' in res.text

    res = await signed(f"/voice/hold-accept?cid={cid}", {"Digits": "1"})
    assert 'startConferenceOnEnter="true"' in res.text and f"jarvis-hold-{cid}" in res.text
    assert (await voice_calls.get_call(cid))["status"] == "connected"

    # Connected calls stay live on the dashboard until the conference ends.
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "completed"})
    assert outcomes[0]["status"] == "connected"
    assert outcomes[0]["message"].startswith("Connected you with a person at Rogers after 12:0")


async def test_voicemail_or_no_key_press_lets_the_agent_go(signed, outcomes, twilio_calls):
    cid = (await hold_call(status="transferring", answered_at=ago(5), human_at=ago(0)))["call_id"]
    res = await signed(f"/voice/hold-accept?cid={cid}", {"Digits": ""})
    assert "<Hangup" in res.text and "Conference" not in res.text
    released = twilio_calls.updated[0]
    assert released["sid"] == "CA-company" and "couldn't reach my client" in released["twiml"]
    assert (await voice_calls.get_call(cid))["status"] == "missed"
    assert outcomes[0]["status"] == "failed" and "couldn't reach you" in outcomes[0]["message"]

    # The user's leg ending afterwards changes nothing.
    await signed(f"/voice/hold-user-status?cid={cid}", {"CallStatus": "completed"})
    assert len(outcomes) == 1 and len(twilio_calls.updated) == 1


async def test_user_not_answering_lets_the_agent_go(signed, outcomes, twilio_calls):
    cid = (await hold_call(status="transferring", answered_at=ago(5), human_at=ago(0)))["call_id"]
    await signed(f"/voice/hold-user-status?cid={cid}", {"CallStatus": "no-answer"})
    assert twilio_calls.updated[0]["sid"] == "CA-company"
    assert "picked up after 5:0" in outcomes[0]["message"]


async def test_hold_connect_for_a_finished_call_hangs_up(signed):
    cid = (await hold_call(status="ended"))["call_id"]
    assert "<Hangup" in (await signed(f"/voice/hold-connect?cid={cid}", {"CallSid": "CA-user"})).text


# ── The tool ──────────────────────────────────────────────────────────────────

async def test_needs_the_users_phone_number(client):
    user, headers = await make_user(client)
    result = await calling.hold_for_me({"user_id": user["id"], "business_name": "Rogers",
                                        "phone_number": "+18887643771"})
    assert result["status"] == "error" and "phone number" in result["message"]


async def test_simulated_without_twilio_keys(client):
    user, headers = await make_user(client)
    await client.post("/memory", json={"key": "phone", "value": "(416) 555-0123"}, headers=headers)
    result = await calling.hold_for_me({"user_id": user["id"], "business_name": "Rogers"})
    assert result["simulated"] is True and result["status"] == "connected"
    assert result["message"].startswith("Simulated: Jarvis would wait on hold with Rogers and call you at +14165550123")


async def test_needs_approval_then_dials_with_a_time_limit(client, twilio_calls, monkeypatch):
    async def plan(system, user, **_):
        return HOLD_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)

    _, headers = await make_user(client)
    await client.post("/memory", json={"key": "phone", "value": "416-555-0123"}, headers=headers)
    task_id = (await client.post("/command", json={"user_input": "call Rogers and wait on hold for me"},
                                 headers=headers)).json()["task_id"]
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] == "awaiting_approval" and twilio_calls.placed == []
    assert task["steps"][0]["output"]["message"] == (
        "Call Rogers about “my internet keeps dropping”, get through their phone menu and wait on hold "
        "(up to 30 min), then call you at +14165550123 when a person answers")

    await client.post(f"/tasks/{task_id}/approve", headers=headers)
    placed = twilio_calls.placed[0]
    assert placed["to"] == "+15559998888"  # TEST_BUSINESS_PHONE still wins
    assert placed["time_limit"] == (settings.MAX_HOLD_MINUTES + settings.MAX_CONNECTED_MINUTES) * 60
    cid = placed["url"].split("cid=")[1]

    # The dashboard shows the phase and how long Jarvis has been on hold.
    await voice_calls.update_call(cid, status="on-hold", hold_started_at=ago(2))
    live = (await client.get("/voice/active", headers=headers)).json()["active_calls"][0]
    assert live["status"] == "on-hold" and live["purpose"] == "hold" and live["on_hold_since"]


def test_phone_numbers_are_normalised():
    assert hold_flow.e164("(416) 555-0123") == "+14165550123"
    assert hold_flow.e164("1 416 555 0123") == "+14165550123"
    assert hold_flow.e164("+44 20 7946 0958") == "+442079460958"
    assert hold_flow.e164("555-0123") is None
    assert hold_flow.e164(None) is None
