"""Call screening: Jarvis answers the Twilio number for anyone who isn't the user."""
import pytest

import app.services.screening as screening
from app.core.config import settings
from app.services import voice_calls
from tests.conftest import make_user
from tests.test_voice import signed  # noqa: F401  (fixture)

STRANGER = "+16475550199"


@pytest.fixture
def screener(monkeypatch):
    """Scripted answers from the screening model, in order. Records what it was sent."""
    queue, sent = [], []

    async def fake(system, user, **_):
        sent.append(__import__("json").loads(user))
        return queue.pop(0)
    monkeypatch.setattr(screening, "complete_json", fake)
    return queue, sent


def line(reply, category="unknown", done=False, **extra):
    return {"reply": reply, "category": category, "done": done, **extra}


async def ring(signed, caller=STRANGER):  # noqa: F811
    res = await signed("/voice/incoming", {"CallSid": "CA77", "From": caller})
    cid = res.text.split("cid=")[1].split('"')[0] if "cid=" in res.text else None
    return res, cid


async def test_unknown_caller_is_screened_and_leaves_a_message(client, signed, screener):  # noqa: F811
    queue, sent = screener
    user, headers = await make_user(client)
    await client.post("/memory", json={"key": "name", "value": "Ada"}, headers=headers)
    await client.post("/memory", json={"key": "phone", "value": "(416) 555-0123"}, headers=headers)

    res, cid = await ring(signed)
    assert "This is Jarvis, Ada's AI assistant" in res.text and "who's calling" in res.text
    assert f"/voice/screen-respond?cid={cid}" in res.text

    queue.append(line("Thanks Maria. Is there a message for Ada?", "appointment",
                      caller_name="Maria from Bloor Dental", reason="confirm Tuesday's cleaning"))
    reply = await signed(f"/voice/screen-respond?cid={cid}", {"SpeechResult": "Hi, it's Maria from Bloor Dental"})
    assert "Is there a message for Ada?" in reply.text and "<Hangup" not in reply.text
    assert sent[0]["FACTS"]["owner"] == "Ada" and sent[0]["FACTS"]["caller_number"] == STRANGER

    queue.append(line("Got it, I'll pass that on. Goodbye!", "appointment", done=True,
                      message="Please call back to confirm the 2pm cleaning", callback="416-555-0100",
                      summary="Maria from Bloor Dental wants you to confirm Tuesday's 2pm cleaning."))
    end = await signed(f"/voice/screen-respond?cid={cid}", {"SpeechResult": "Just call us back to confirm 2pm"})
    assert "<Hangup" in end.text

    calls = (await client.get("/voice/calls", headers=headers)).json()["calls"]
    assert len(calls) == 1
    call = calls[0]
    assert call["purpose"] == "screen" and call["direction"] == "inbound" and call["status"] == "screened"
    assert call["caller"] == STRANGER and call["caller_name"] == "Maria from Bloor Dental"
    assert call["reason"] == "confirm Tuesday's cleaning" and call["category"] == "appointment"
    assert call["message"] == "Please call back to confirm the 2pm cleaning" and call["callback"] == "416-555-0100"
    assert call["summary"].startswith("Maria from Bloor Dental")
    detail = (await client.get(f"/voice/calls/{cid}", headers=headers)).json()
    assert len(detail["transcript"]) == 5

    # Only the owner sees it.
    _, bob = await make_user(client, name="Bob", email="bob@example.com")
    assert (await client.get(f"/voice/calls/{cid}", headers=bob)).status_code == 404


async def test_spam_gets_a_polite_goodbye(client, signed, screener):  # noqa: F811
    queue, _ = screener
    await make_user(client)
    _, cid = await ring(signed)
    queue.append(line("Thanks, but they're not interested. Have a good day!", "spam", reason="car warranty"))
    res = await signed(f"/voice/screen-respond?cid={cid}", {"SpeechResult": "We've been trying to reach you about "
                                                                             "your car's extended warranty"})
    assert "not interested" in res.text and "<Hangup" in res.text
    stored = await voice_calls.get_call(cid)
    assert stored["category"] == "spam" and stored["status"] == "screened"


async def test_screening_wraps_up_after_a_few_turns(client, signed, screener, monkeypatch):  # noqa: F811
    queue, _ = screener
    monkeypatch.setattr(settings, "MAX_SCREEN_TURNS", 2)
    await make_user(client)
    _, cid = await ring(signed)
    queue.append(line("Who's calling?"))
    assert "<Hangup" not in (await signed(f"/voice/screen-respond?cid={cid}", {"SpeechResult": "hello"})).text
    queue.append(line("Sorry, who's calling?"))
    res = await signed(f"/voice/screen-respond?cid={cid}", {"SpeechResult": "hello?"})
    assert "<Hangup" in res.text and "I'll pass it on" in res.text


async def test_model_down_still_takes_the_message(client, signed, monkeypatch):  # noqa: F811
    from app.services.llm_service import LLMError

    async def broken(*a, **k):
        raise LLMError("down")
    monkeypatch.setattr(screening, "complete_json", broken)
    _, headers = await make_user(client)
    _, cid = await ring(signed)
    res = await signed(f"/voice/screen-respond?cid={cid}", {"SpeechResult": "It's Sam, call me back about Friday"})
    assert "<Hangup" in res.text
    call = (await client.get("/voice/calls", headers=headers)).json()["calls"][0]
    assert call["message"] == "It's Sam, call me back about Friday"


async def test_silence_ends_a_screened_call(client, signed):  # noqa: F811
    await make_user(client)
    _, cid = await ring(signed)
    path = f"/voice/screen-respond?cid={cid}"
    assert "didn't catch that" in (await signed(path, {"SpeechResult": ""})).text
    assert "didn't catch that" in (await signed(path, {"SpeechResult": ""})).text
    assert "<Hangup" in (await signed(path, {"SpeechResult": ""})).text
    assert (await voice_calls.get_call(cid))["status"] == "ended"


async def test_a_caller_hanging_up_mid_screen_does_not_stay_live(client, signed, monkeypatch):  # noqa: F811
    _, headers = await make_user(client)
    _, cid = await ring(signed)
    assert [c["call_id"] for c in (await client.get("/voice/active", headers=headers)).json()["active_calls"]] == [cid]

    # Twilio sends nothing when an inbound caller hangs up; the record just goes quiet.
    monkeypatch.setattr(voice_calls, "INBOUND_IDLE_SECONDS", -1)
    assert (await client.get("/voice/active", headers=headers)).json()["active_calls"] == []
    listed = (await client.get("/voice/calls", headers=headers)).json()["calls"][0]
    assert listed["status"] == "ended" and listed["active"] is False


async def test_blocked_numbers_are_rejected(client, signed):  # noqa: F811
    _, headers = await make_user(client)
    res = await client.post("/screening/rules", json={"phone": "(647) 555-0199", "action": "block", "label": "Spam"},
                            headers=headers)
    assert res.status_code == 200 and res.json()["phone"] == "6475550199"

    res, _ = await ring(signed)
    assert "<Reject" in res.text and "<Say" not in res.text
    call = (await client.get("/voice/calls", headers=headers)).json()["calls"][0]
    assert call["status"] == "blocked" and call["caller"] == STRANGER


async def test_allowed_numbers_are_put_through(client, signed):  # noqa: F811
    _, headers = await make_user(client)
    await client.post("/memory", json={"key": "phone", "value": "+1 416 555 0123"}, headers=headers)
    await client.post("/screening/rules", json={"phone": STRANGER, "action": "allow", "label": "Mom"}, headers=headers)
    res, _ = await ring(signed)
    assert "<Dial" in res.text and "+1 416 555 0123" in res.text and "putting you through" in res.text
    call = (await client.get("/voice/calls", headers=headers)).json()["calls"][0]
    assert call["status"] == "forwarded"


async def test_allowed_without_a_saved_phone_is_still_screened(client, signed):  # noqa: F811
    _, headers = await make_user(client)
    await client.post("/screening/rules", json={"phone": STRANGER, "action": "allow"}, headers=headers)
    res, cid = await ring(signed)
    assert "<Dial" not in res.text and cid


async def test_the_user_calling_their_own_number_is_not_screened(client, signed, monkeypatch):  # noqa: F811
    import app.api.voice as voice

    async def fake_chat(messages, **_):
        return "Sure."
    monkeypatch.setattr(voice, "complete_chat", fake_chat)
    _, headers = await make_user(client)
    await client.post("/memory", json={"key": "name", "value": "Ada"}, headers=headers)
    await client.post("/memory", json={"key": "phone", "value": STRANGER}, headers=headers)
    res, _ = await ring(signed)
    assert "Hi Ada, it's Jarvis" in res.text and "/voice/inbound-respond" in res.text


async def test_owner_is_the_first_account_unless_configured(client, monkeypatch):
    ada, ada_headers = await make_user(client)
    bob, bob_headers = await make_user(client, name="Bob", email="bob@example.com")
    assert await screening.owner_id() == ada["id"]
    assert (await client.get("/screening", headers=ada_headers)).json()["owner"] is True
    assert (await client.get("/screening", headers=bob_headers)).json()["owner"] is False

    monkeypatch.setattr(settings, "SCREENING_OWNER_EMAIL", "Bob@Example.com")
    assert await screening.owner_id() == bob["id"]
    monkeypatch.setattr(settings, "CALL_SCREENING", False)
    assert await screening.owner_id() is None


async def test_no_accounts_means_no_screening(client, signed, monkeypatch):  # noqa: F811
    import app.api.voice as voice

    async def fake_chat(messages, **_):
        return "Hello."
    monkeypatch.setattr(voice, "complete_chat", fake_chat)
    res, _ = await ring(signed)
    assert "/voice/inbound-respond" in res.text


async def test_managing_rules(client):
    _, headers = await make_user(client)
    _, bob = await make_user(client, name="Bob", email="bob@example.com")
    assert (await client.post("/screening/rules", json={"phone": "12345678", "action": "maybe"},
                              headers=headers)).status_code == 422
    assert (await client.post("/screening/rules", json={"phone": "call me", "action": "block"},
                              headers=headers)).status_code == 422

    first = (await client.post("/screening/rules", json={"phone": STRANGER, "action": "block"}, headers=headers)).json()
    again = (await client.post("/screening/rules", json={"phone": "647-555-0199", "action": "allow", "label": "Sam"},
                               headers=headers)).json()
    assert again["rule_id"] == first["rule_id"] and again["action"] == "allow" and again["label"] == "Sam"
    assert [r["action"] for r in (await client.get("/screening", headers=headers)).json()["rules"]] == ["allow"]

    assert (await client.delete(f"/screening/rules/{first['rule_id']}", headers=bob)).status_code == 404
    assert (await client.delete(f"/screening/rules/{first['rule_id']}", headers=headers)).status_code == 204
    assert (await client.get("/screening", headers=headers)).json()["rules"] == []


async def test_a_name_containing_bye_does_not_end_the_call(client, signed, screener):  # noqa: F811
    queue, _ = screener
    await make_user(client)
    _, cid = await ring(signed)
    queue.append(line("Thanks Mr. Byers, what's it about?"))
    res = await signed(f"/voice/screen-respond?cid={cid}", {"SpeechResult": "Hi, it's Tom Byers"})
    assert "<Hangup" not in res.text


async def test_a_number_that_keeps_calling_is_rejected(client, signed, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "SCREEN_CALLS_PER_HOUR", 2)
    user, headers = await make_user(client)
    for _ in range(2):
        res, cid = await ring(signed)
        assert cid and "<Reject" not in res.text
    res, cid = await ring(signed)
    assert "<Reject" in res.text and cid is None

    calls = (await client.get("/voice/calls", headers=headers)).json()["calls"]
    assert calls[0]["status"] == "blocked" and "too many times" in calls[0]["summary"]
    # Someone else calling isn't affected.
    res, cid = await ring(signed, caller="+16475550100")
    assert cid and "<Reject" not in res.text


async def test_screening_limit_can_be_turned_off(client, signed, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "SCREEN_CALLS_PER_HOUR", 0)
    await make_user(client)
    for _ in range(4):
        res, cid = await ring(signed)
        assert cid
