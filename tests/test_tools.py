from datetime import date, time

import httpx
import pytest
import respx

from app.agents.executor import execute_plan
from app.core.config import settings
from app.tools import calling
from app.tools.search_tool import search_places
from app.tools.timeparse import find_offered_time, parse_date, parse_time, time_window

FRIDAY = date(2026, 12, 11)


# ── timeparse ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, expected", [
    ("today", FRIDAY),
    ("tomorrow", date(2026, 12, 12)),
    ("2026-12-20", date(2026, 12, 20)),
    ("monday", date(2026, 12, 14)),
    ("friday", date(2026, 12, 18)),          # same weekday means next week
    ("next tuesday", date(2026, 12, 15)),
    ("December 24", date(2026, 12, 24)),
    ("jan 3", date(2027, 1, 3)),              # already passed this year → next year
    (None, date(2026, 12, 12)),
])
def test_parse_date(text, expected):
    assert parse_date(text, today=FRIDAY) == expected


def test_parse_date_rejects_nonsense():
    with pytest.raises(ValueError):
        parse_date("whenever", today=FRIDAY)


@pytest.mark.parametrize("text, expected", [
    ("14:30", time(14, 30)), ("2pm", time(14)), ("2:30 PM", time(14, 30)), ("12am", time(0)),
    ("12pm", time(12)), ("at 3", time(15)), ("9", time(9)), ("10:15", time(10, 15)),
    ("afternoon", time(14)), ("morning", time(10)), ("noon", time(12)), ("", time(14)), ("soon", time(14)),
])
def test_parse_time(text, expected):
    assert parse_time(text) == expected


def test_time_window_and_offered_time():
    assert time_window("afternoon") == (time(12), time(17))
    assert time_window("15:00") == (time(15), time(16))
    assert time_window("") == (time(8), time(21))
    assert find_offered_time("We have 2pm or 3:30pm open") == "2pm"
    assert find_offered_time("how about 3:30 p.m.?") == "3:30pm"
    assert find_offered_time("we're open until late") is None


# ── search ────────────────────────────────────────────────────────────────────

async def test_search_without_key_is_clearly_simulated():
    result = await search_places({"query": "dentist"})
    assert result["simulated"] is True
    assert result["location"] == settings.DEFAULT_LOCATION
    assert result["top_pick"]["name"] == "Sample Dentist Co."


async def test_search_uses_places_api_new(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_MAPS_API_KEY", "key")
    with respx.mock:
        route = respx.post("https://places.googleapis.com/v1/places:searchText").mock(
            return_value=httpx.Response(200, json={"places": [{
                "id": "p1", "displayName": {"text": "Throne Barbershop"}, "formattedAddress": "1 Queen St",
                "rating": 4.8, "userRatingCount": 300, "internationalPhoneNumber": "+1 416-555-0100",
                "currentOpeningHours": {"openNow": True}, "googleMapsUri": "https://maps.google.com/?cid=1",
                "location": {"latitude": 43.65, "longitude": -79.38},
            }]}))
        result = await search_places({"query": "barber", "location": "Toronto"})
    assert route.calls[0].request.headers["X-Goog-Api-Key"] == "key"
    assert result["top_pick"] == {
        "name": "Throne Barbershop", "address": "1 Queen St", "rating": 4.8, "reviews": 300,
        "phone_number": "+1 416-555-0100", "open_now": True, "maps_url": "https://maps.google.com/?cid=1",
        "place_id": "p1", "location": {"lat": 43.65, "lng": -79.38},
    }


async def test_search_falls_back_to_legacy_api(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_MAPS_API_KEY", "key")
    with respx.mock:
        respx.post("https://places.googleapis.com/v1/places:searchText").mock(
            return_value=httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}}))
        respx.get("https://maps.googleapis.com/maps/api/geocode/json").mock(return_value=httpx.Response(
            200, json={"status": "OK", "results": [{"geometry": {"location": {"lat": 43.6, "lng": -79.4}}}]}))
        respx.get("https://maps.googleapis.com/maps/api/place/nearbysearch/json").mock(return_value=httpx.Response(
            200, json={"status": "OK", "results": [{"name": "Legacy Cuts", "vicinity": "2 King St", "place_id": "L1",
                                                     "rating": 4.5, "opening_hours": {"open_now": False}}]}))
        respx.get("https://maps.googleapis.com/maps/api/place/details/json").mock(return_value=httpx.Response(
            200, json={"result": {"formatted_phone_number": "(416) 555-0199"}}))
        result = await search_places({"query": "barber", "location": "Toronto"})
    assert result["top_pick"]["name"] == "Legacy Cuts"
    assert result["top_pick"]["phone_number"] == "(416) 555-0199"
    assert result["top_pick"]["open_now"] is False


async def test_search_reports_bad_location(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_MAPS_API_KEY", "key")
    with respx.mock:
        respx.post("https://places.googleapis.com/v1/places:searchText").mock(return_value=httpx.Response(403))
        respx.get("https://maps.googleapis.com/maps/api/geocode/json").mock(
            return_value=httpx.Response(200, json={"status": "ZERO_RESULTS", "results": []}))
        with pytest.raises(RuntimeError, match="Could not find the location"):
            await search_places({"query": "barber", "location": "Atlantis"})


# ── calling ───────────────────────────────────────────────────────────────────

class FakeTwilio:
    """Stands in for twilio.rest.Client: records calls placed and live calls updated."""
    placed: list[dict] = []
    updated: list[dict] = []

    def __init__(self, *args):
        self.calls = self

    def create(self, **kwargs):
        FakeTwilio.placed.append(kwargs)
        return type("Call", (), {"sid": f"CA{len(FakeTwilio.placed)}23"})()

    def __call__(self, sid):
        """client.calls(sid).update(twiml=...) redirects a call that's already connected."""
        return type("CallContext", (), {"update": lambda _, **kw: FakeTwilio.updated.append({"sid": sid, **kw})})()


@pytest.fixture
def twilio(monkeypatch):
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "token")
    monkeypatch.setattr(settings, "TWILIO_PHONE_NUMBER", "+15550001111")
    import twilio.rest
    monkeypatch.setattr(twilio.rest, "Client", FakeTwilio)
    FakeTwilio.placed, FakeTwilio.updated = [], []
    return FakeTwilio


async def test_real_businesses_are_not_called_by_default(twilio):
    result = await calling.call_business({"business_name": "Throne", "phone_number": "+14165550100"})
    assert result["status"] == "skipped"
    assert "ALLOW_REAL_BUSINESS_CALLS" in result["message"]
    assert twilio.placed == []


async def test_test_number_overrides_business_number(twilio, monkeypatch):
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    result = await calling.call_business({"business_name": "Throne", "phone_number": "+14165550100",
                                          "service": "haircut", "task_id": "t1"})
    assert result["status"] == "calling"
    placed = twilio.placed[0]
    assert placed["to"] == "+15559998888"
    assert placed["url"] == f"https://jarvis.example.test/voice/outbound?cid={result['call_id']}"
    assert "status-callback" in placed["status_callback"]

    from app.services import voice_calls
    call = await voice_calls.get_call(result["call_id"])
    assert call["call_sid"] == "CA123" and call["task_id"] == "t1" and call["service"] == "haircut"


async def test_call_needs_public_url(twilio, monkeypatch):
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    monkeypatch.setattr(settings, "PUBLIC_URL", "")
    monkeypatch.setattr(settings, "NGROK_API_URLS", "")
    result = await calling.call_business({"business_name": "Throne"})
    assert result["status"] == "error" and "PUBLIC_URL" in result["message"]


# ── executor gating ───────────────────────────────────────────────────────────

async def test_calendar_add_waits_for_a_real_call(twilio, monkeypatch):
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    monkeypatch.setattr(settings, "REQUIRE_CALL_APPROVAL", False)
    plan = {"steps": [
        {"tool": "search_places", "params": {"query": "barber"}},
        {"tool": "call_business", "params": {"service": "haircut"}},
        {"tool": "add_to_calendar", "params": {}},
    ]}
    result = await execute_plan(plan, user_id=None)
    statuses = [r["status"] for r in result["results"]]
    assert statuses == ["completed", "completed", "deferred"]
    assert result["results"][1]["output"]["status"] == "calling"
    assert result["status"] == "completed"


async def test_nothing_to_add_when_call_was_skipped(twilio):
    plan = {"steps": [
        {"tool": "call_business", "params": {"business_name": "Throne", "phone_number": "+14165550100"}},
        {"tool": "add_to_calendar", "params": {}},
    ]}
    result = await execute_plan(plan, user_id=None)
    assert [r["status"] for r in result["results"]] == ["skipped", "skipped"]
    assert "ALLOW_REAL_BUSINESS_CALLS" in result["results"][0]["output"]["message"]
    assert result["status"] == "failed"


async def test_tool_exceptions_become_failed_steps(monkeypatch):
    async def boom(params):
        raise RuntimeError("maps exploded")
    import app.agents.executor as executor
    monkeypatch.setitem(executor.TOOLS, "search_places", boom)
    result = await execute_plan({"steps": [{"tool": "search_places", "params": {}},
                                           {"tool": "check_calendar", "params": {"date": "today"}}]}, user_id=None)
    assert result["results"][0]["status"] == "failed"
    assert result["results"][0]["output"]["message"] == "maps exploded"
    assert result["status"] == "partial"


async def test_real_calls_pause_for_approval(twilio, monkeypatch):
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    plan = {"steps": [
        {"tool": "search_places", "params": {"query": "barber"}},
        {"tool": "call_business", "params": {"service": "haircut", "date": "2026-12-15", "time": "afternoon"}},
        {"tool": "add_to_calendar", "params": {}},
    ]}
    paused = await execute_plan(plan, user_id=None)
    assert paused["status"] == "awaiting_approval" and paused["paused_at"] == 1
    assert len(paused["results"]) == 2 and twilio.placed == []
    assert paused["results"][1]["output"]["message"] == "Call Sample Barber Co. to book a haircut on Tue Dec 15, afternoon"

    resumed = await execute_plan(plan, user_id=None, start_at=1, facts=paused["facts"], approved=True)
    assert [r["status"] for r in resumed["results"]] == ["completed", "deferred"]
    assert twilio.placed[0]["to"] == "+15559998888"


async def test_restaurant_reservation_is_a_reservation(monkeypatch):
    result = await calling.call_business({"business_name": "Pai", "service": "table", "party_size": "4", "date": "2026-12-15", "time": "7pm"})
    assert result["simulated"] and "reserve a table for 4 on Tue Dec 15, 7pm" in result["message"]


def test_placeholders_are_not_read_as_times():
    assert time_window("HH:00") == (time(8), time(21))
    assert time_window("HH:MM") == (time(8), time(21))


def test_friendly_time():
    from app.tools.timeparse import friendly_time
    assert friendly_time("19:00") == "7pm"
    assert friendly_time("14:30") == "2:30pm"
    assert friendly_time("09:00") == "9am"
    assert friendly_time("afternoon") == "afternoon"


def test_planner_prompt_lists_real_dates(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import app.agents.planner as planner
    monkeypatch.setattr(planner, "now", lambda: datetime(2026, 12, 12, 18, 0, tzinfo=ZoneInfo("America/Toronto")))
    prompt = planner._system_prompt()
    assert "- Friday Dec 18: 2026-12-18" in prompt
    assert "- Sunday Dec 13: 2026-12-13 (tomorrow)" in prompt


async def test_quotes_prefer_different_businesses(monkeypatch):
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    from app.tools.calling import describe, prepare
    chain = lambda i: {"name": "Great Canadian Oil Change", "phone_number": f"+1613555000{i}"}  # noqa: E731
    call = await prepare("get_quotes", {
        "business_name": "Great Canadian Oil Change", "phone_number": "+16135550000", "question": "How much?",
        "alternatives": [chain(1), chain(2), {"name": "Mr. Lube", "phone_number": "+16135550003"},
                         {"name": "Jiffy", "phone_number": "+16135550004"}]})
    names = [call["business_name"]] + [q["name"] for q in call["quote_queue"]]
    assert names == ["Great Canadian Oil Change", "Mr. Lube", "Jiffy"]
    assert describe(call) == "Call Great Canadian Oil Change, Mr. Lube and Jiffy one after another and ask: “How much?”"


async def test_stock_check_calls_every_branch_once(monkeypatch):
    """Unlike quotes, two branches of one chain can stock differently, so both get a call."""
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    from app.tools.calling import describe, prepare
    call = await prepare("check_stock", {
        "business_name": "Best Buy", "phone_number": "+14165550200", "item": "the Pixel 9 in black",
        "alternatives": [{"name": "Best Buy", "phone_number": "+14165550200"},  # same store listed twice
                         {"name": "Best Buy", "phone_number": "+14165550201"},
                         {"name": "Staples", "phone_number": "+14165550202"},
                         {"name": "Visions", "phone_number": "+14165550203"}]})
    assert call["purpose"] == "stock" and call["question"] == "do you have the Pixel 9 in black in stock?"
    assert [call["business_phone"]] + [q["phone_number"] for q in call["quote_queue"]] == [
        "+14165550200", "+14165550201", "+14165550202"]
    assert describe(call) == ("Call Best Buy, Best Buy and Staples one after another "
                              "to check if they have the Pixel 9 in black in stock")
    assert (await prepare("check_stock", {"business_name": "Best Buy", "phone_number": "+1"}))["status"] == "error"
    assert (await prepare("check_stock", {"item": "a PS5"}))["status"] == "skipped"


async def test_stock_check_without_twilio_is_clearly_simulated(monkeypatch):
    for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER"):
        monkeypatch.setattr(settings, key, "")
    result = await calling.check_stock({
        "business_name": "Best Buy", "phone_number": "+14165550200", "item": "a PS5",
        "alternatives": [{"name": "Walmart", "phone_number": "+14165550201"},
                         {"name": "EB Games", "phone_number": "+14165550202"}]})
    assert result["simulated"] is True and result["status"] == "checked"
    assert result["message"] == "Simulated stock check of 3 stores, set Twilio keys to really call"
    assert [s["in_stock"] for s in result["stores"]] == [True, None, False]
    assert all(s["notes"].startswith("(simulated)") for s in result["stores"])


async def test_daily_call_cap(twilio, monkeypatch):
    from datetime import datetime, timedelta

    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    monkeypatch.setattr(settings, "MAX_CALLS_PER_DAY", 2)
    params = {"business_name": "Throne", "service": "haircut", "user_id": "ada"}

    for _ in range(2):
        assert (await calling.call_business(params))["status"] == "calling"
    blocked = await calling.call_business(params)
    assert blocked["status"] == "skipped"
    assert "Daily limit of 2 calls" in blocked["message"]
    assert len(twilio.placed) == 2

    # Someone else still has their own allowance.
    assert (await calling.call_business({**params, "user_id": "grace"}))["status"] == "calling"

    # A new day starts a new count.
    tomorrow = datetime.now(calling.now().tzinfo) + timedelta(days=1)
    monkeypatch.setattr(calling, "now", lambda: tomorrow)
    assert (await calling.call_business(params))["status"] == "calling"
    assert len(twilio.placed) == 4


async def test_daily_call_cap_can_be_turned_off(twilio, monkeypatch):
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    monkeypatch.setattr(settings, "MAX_CALLS_PER_DAY", 0)
    for _ in range(5):
        assert (await calling.call_business({"business_name": "Throne", "user_id": "ada"}))["status"] == "calling"


def _at(hour: int, minute: int = 0):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return lambda: datetime(2026, 12, 14, hour, minute, tzinfo=ZoneInfo("America/Toronto"))


async def test_no_business_calls_outside_calling_hours(twilio, monkeypatch):
    monkeypatch.setattr(settings, "BUSINESS_CALL_HOURS", "08:00-21:00")
    monkeypatch.setattr(settings, "ALLOW_REAL_BUSINESS_CALLS", True)
    params = {"business_name": "Throne", "phone_number": "+14165550100", "user_id": "ada"}

    monkeypatch.setattr(calling, "now", _at(1, 30))
    late = await calling.call_business(params)
    assert late["status"] == "skipped"
    assert late["message"] == "Jarvis only calls businesses between 8am and 9pm, ask again then"
    monkeypatch.setattr(calling, "now", _at(21, 0))
    assert (await calling.call_business(params))["status"] == "skipped"
    assert twilio.placed == []

    monkeypatch.setattr(calling, "now", _at(8, 0))
    assert (await calling.call_business(params))["status"] == "calling"


async def test_calling_hours_skip_test_mode_and_can_be_off(twilio, monkeypatch):
    monkeypatch.setattr(calling, "now", _at(2))
    monkeypatch.setattr(settings, "BUSINESS_CALL_HOURS", "08:00-21:00")
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    assert (await calling.call_business({"business_name": "Throne"}))["status"] == "calling"

    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "")
    monkeypatch.setattr(settings, "ALLOW_REAL_BUSINESS_CALLS", True)
    for value in ("", "whenever"):  # off, and a typo that is ignored rather than blocking every call
        monkeypatch.setattr(settings, "BUSINESS_CALL_HOURS", value)
        assert (await calling.call_business({"business_name": "Throne", "phone_number": "+14165550100"}))["status"] \
            == "calling"


def test_closed_places_are_called_last():
    from app.agents.executor import _learn

    facts = {}
    _learn("search_places", {"results": [
        {"name": "Closed Cuts", "phone_number": "+14165550001", "open_now": False},
        {"name": "Unknown Hours", "phone_number": "+14165550002", "open_now": None},
        {"name": "Open Barber", "phone_number": "+14165550003", "open_now": True},
    ]}, facts)
    assert facts["business_name"] == "Unknown Hours"
    assert [a["name"] for a in facts["alternatives"]] == ["Open Barber", "Closed Cuts"]
