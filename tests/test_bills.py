"""Lower my bill: ask for offers once a person answers, record them, never accept, never invent account details."""
from datetime import datetime, timedelta, timezone

import app.agents.planner as planner
from app.services import voice_calls
from app.tools import calling
from tests.conftest import make_user
from tests.test_voice import extractor, outcomes, signed, twilio_calls  # noqa: F401  (fixtures)

BILLS_PLAN = {"goal": "Ask Rogers for a better internet deal", "steps": [
    {"tool": "lower_my_bill", "params": {"business_name": "Rogers", "phone_number": "+18887643771",
                                         "service": "internet", "current_bill": "$85/month"}},
]}
OFFER = {"price": "$55/month", "term": "12 months", "conditions": "2-year term"}


def ago(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def agent(reply, outcome="continue", **extra):
    """A scripted reply from the bills model."""
    return {"reply": reply, "outcome": outcome, "offer": None, "needs_verification": False, **extra}


async def bills_call(**fields):
    defaults = {"purpose": "bills", "business_name": "Rogers", "business_phone": "+18887643771", "client_name": "Ada",
                "service": "internet", "current_bill": "$85/month", "user_phone": "+14165550123",
                "status": "in-progress", "task_id": "t1", "step_position": 0, "call_sid": "CA-company",
                "answered_at": ago(9), "human_at": ago(1), "offers": []}
    return await voice_calls.create_call(**{**defaults, **fields})


async def say(signed, cid, text):
    return await signed(f"/voice/booking-respond?cid={cid}", {"SpeechResult": text})


async def test_records_the_offer_and_never_accepts_it(signed, extractor, outcomes):
    cid = (await bills_call(status="on-hold", human_at=None, hold_started_at=ago(8)))["call_id"]

    extractor.append({"heard": "human", "press": None, "say": None})
    res = await signed(f"/voice/hold-respond?cid={cid}",
                       {"SpeechResult": "Thanks for calling Rogers, this is Sam, how can I help?"})
    assert "calling for my client, Ada, about their internet bill, which is $85/month right now" in res.text
    assert f"/voice/booking-respond?cid={cid}" in res.text and "Conference" not in res.text
    call = await voice_calls.get_call(cid)
    assert call["status"] == "in-progress" and call["transcript"][call["talk_from"]]["role"] == "assistant"

    extractor.append(agent("Oh nice, and is there anything better than that?", offer=OFFER))
    await say(signed, cid, "I can do 55 a month for 12 months if you sign a 2-year term.")
    assert (await voice_calls.get_call(cid))["offers"] == [OFFER]

    # The model says yes to applying it: code steps in.
    extractor.append(agent("Yes please, go ahead!"))
    res = await say(signed, cid, "That's the best I've got. Want me to apply it to the account?")
    assert "can't accept anything on my client's behalf" in res.text and "go ahead" not in res.text

    extractor.append(agent("Perfect, thanks so much for your help, goodbye!", "done"))
    assert "<Hangup" in (await say(signed, cid, "No problem, have a good one.")).text
    done = outcomes[0]
    assert done["status"] == "offered" and done["offers"] == [OFFER]
    assert done["message"] == ("Rogers will drop it to $55/month for 12 months (2-year term). "
                               "Nothing was accepted, call them back to take one")


async def test_accepting_in_any_words_is_replaced(signed, extractor):
    cid = (await bills_call(offers=[OFFER]))["call_id"]
    extractor.append(agent("Great, I'll take it!"))
    res = await say(signed, cid, "So 55 a month, how does that sound?")
    assert "I'll take it" not in res.text and "can't accept anything" in res.text


async def test_verification_connects_the_account_holder(signed, extractor, outcomes, twilio_calls):
    cid = (await bills_call(offers=[OFFER]))["call_id"]
    # The model tries to make up an account number; code never lets it be said.
    extractor.append(agent("Sure, it's 1234 5678."))
    res = await say(signed, cid, "Before I can go further, can I get the account number?")
    assert "1234" not in res.text and "bring my client, the account holder, on the line" in res.text
    assert f"jarvis-hold-{cid}" in res.text and 'startConferenceOnEnter="false"' in res.text
    assert twilio_calls.placed[0]["to"] == "+14165550123"
    assert (await voice_calls.get_call(cid))["status"] == "transferring"

    await signed(f"/voice/hold-accept?cid={cid}", {"Digits": "1"})
    await signed(f"/voice/status-callback?cid={cid}", {"CallStatus": "completed"})
    assert outcomes[0]["status"] == "connected"
    assert outcomes[0]["message"] == ("Rogers needed to verify the account, so I connected you. "
                                      "Best so far: $55/month for 12 months (2-year term).")


async def test_checking_offers_is_not_a_verification(signed, extractor, twilio_calls):
    cid = (await bills_call())["call_id"]
    extractor.append(agent("Sure, take your time."))
    res = await say(signed, cid, "Let me verify what promotions are available for you.")
    assert "take your time" in res.text and "Conference" not in res.text and twilio_calls.placed == []


async def test_verification_without_a_phone_number_ends_politely(signed, extractor, outcomes, twilio_calls):
    cid = (await bills_call(user_phone=None))["call_id"]
    extractor.append(agent("Sure thing!", needs_verification=True))
    res = await say(signed, cid, "Can you confirm the security answer on the account?")
    assert "I'll have my client call back" in res.text and "<Hangup" in res.text
    assert twilio_calls.placed == []
    assert outcomes[0]["status"] == "no_offer" and "verify the account holder" in outcomes[0]["message"]


async def test_no_offers_is_reported(signed, extractor, outcomes):
    cid = (await bills_call())["call_id"]
    extractor.append(agent("Okay, thanks for checking, bye!", "done"))
    await say(signed, cid, "Sorry, there are no promotions on your plan right now.")
    assert outcomes[0] == {**outcomes[0], "status": "no_offer",
                           "message": "Rogers didn't have any offers to lower your bill"}


async def test_turn_limit_ignores_the_phone_menu(signed, extractor):
    menu = [{"role": "user", "content": f"menu line {i}", "at": ""} for i in range(30)]
    cid = (await bills_call(transcript=menu, talk_from=30))["call_id"]
    extractor.append(agent("Got it, anything else you can offer?"))
    res = await say(signed, cid, "Let me check.")
    assert "anything else" in res.text and "<Hangup" not in res.text


async def test_card_then_call(client, twilio_calls, monkeypatch):
    async def plan(system, user, **_):
        return BILLS_PLAN
    monkeypatch.setattr(planner, "complete_json", plan)
    _, headers = await make_user(client)
    task_id = (await client.post("/command", json={"user_input": "ask Rogers for a better internet deal"},
                                 headers=headers)).json()["task_id"]
    task = (await client.get(f"/tasks/{task_id}", headers=headers)).json()
    assert task["status"] == "awaiting_approval" and twilio_calls.placed == []
    assert task["steps"][0]["output"]["message"] == (
        "Call Rogers about your internet bill, ask what offers they have to keep you and report back. "
        "Jarvis won't accept anything")

    await client.post(f"/tasks/{task_id}/approve", headers=headers)
    cid = twilio_calls.placed[0]["url"].split("cid=")[1]
    call = await voice_calls.get_call(cid)
    assert call["purpose"] == "bills" and call["current_bill"] == "$85/month" and call["user_phone"] is None


async def test_simulated_without_twilio_keys():
    result = await calling.lower_my_bill({"business_name": "Bell", "service": "phone"})
    assert result["simulated"] is True and result["status"] == "offered"
    assert result["message"].startswith("Simulated: Bell will drop it to $55/month")
