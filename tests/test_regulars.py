"""Regulars: the places a user keeps booking, remembered per service."""
import pytest

import app.agents.executor as executor
from app.agents.executor import execute_plan
from app.core.config import settings
from app.services import bookings
from tests.conftest import make_user


async def _book(user_id: str, business: str, service: str = "haircut", day: str = "2026-11-03",
                time: str = "2pm", phone: str = "+14165550100", **extra) -> None:
    await bookings.record_booking({"user_id": user_id, "business_name": business, "business_phone": phone,
                                   "address": f"1 {business} St", "service": service, "date": day,
                                   "booked_time": time, **extra}, calendar_event_id=None)


async def test_regular_is_the_last_business_booked_for_a_service(client):
    user, _ = await make_user(client)
    await _book(user["id"], "Throne Barbers", day="2026-09-01")
    await _book(user["id"], "High Altitude Barbershop", day="2026-10-01")
    await _book(user["id"], "High Altitude Barbershop", day="2026-11-01", time="10am")
    await _book(user["id"], "Bloor Dental", service="Cleaning", day="2026-08-01", phone="+14165550199")

    regulars = await bookings.list_regulars(user["id"])
    assert [r["service"] for r in regulars] == ["haircut", "cleaning"]
    haircut = regulars[0]
    assert haircut["business_name"] == "High Altitude Barbershop"
    assert haircut["phone_number"] == "+14165550100" and haircut["address"] == "1 High Altitude Barbershop St"
    assert haircut["time"] == "10am" and haircut["last_date"] == "2026-11-01"
    assert haircut["visits"] == 2


async def test_find_regular_matches_service_words(client):
    user, _ = await make_user(client)
    await _book(user["id"], "High Altitude Barbershop", service="Haircut")

    assert (await bookings.find_regular(user["id"], "haircut"))["business_name"] == "High Altitude Barbershop"
    assert (await bookings.find_regular(user["id"], "skin fade haircut"))["business_name"] == "High Altitude Barbershop"
    assert await bookings.find_regular(user["id"], "oil change") is None
    assert await bookings.find_regular(None, "haircut") is None


async def test_cancelled_bookings_and_other_users_are_not_regulars(client):
    ada, _ = await make_user(client)
    bob, _ = await make_user(client, name="Bob", email="bob@example.com")
    await _book(ada["id"], "Throne Barbers")
    booking = (await bookings.list_bookings(ada["id"], include_past=True))[0]
    await bookings.update_booking(str(booking.id), status="cancelled")
    await _book(bob["id"], "High Altitude Barbershop")

    assert await bookings.list_regulars(ada["id"]) == []
    assert [r["business_name"] for r in await bookings.list_regulars(bob["id"])] == ["High Altitude Barbershop"]


async def test_forgetting_a_regular_keeps_the_bookings(client):
    user, _ = await make_user(client)
    await _book(user["id"], "Throne Barbers", day="2026-09-01")
    await _book(user["id"], "High Altitude Barbershop", day="2026-10-01")

    assert await bookings.forget_regular(user["id"], "Haircut") is True
    assert await bookings.list_regulars(user["id"]) == []
    assert len(await bookings.list_bookings(user["id"], include_past=True)) == 2
    assert await bookings.forget_regular(user["id"], "haircut") is False

    # Booking somewhere again makes it a regular again.
    await _book(user["id"], "Throne Barbers", day="2026-12-01")
    assert (await bookings.find_regular(user["id"], "haircut"))["business_name"] == "Throne Barbers"


async def test_regulars_api_lists_and_forgets(client):
    user, headers = await make_user(client)
    _, bob = await make_user(client, name="Bob", email="bob@example.com")
    await _book(user["id"], "High Altitude Barbershop")

    regulars = (await client.get("/regulars", headers=headers)).json()
    assert [(r["service"], r["business_name"], r["time"]) for r in regulars] == [
        ("haircut", "High Altitude Barbershop", "2pm")]
    assert (await client.get("/regulars", headers=bob)).json() == []
    assert (await client.delete("/regulars/haircut", headers=bob)).status_code == 404

    assert (await client.delete("/regulars/haircut", headers=headers)).status_code == 200
    assert (await client.get("/regulars", headers=headers)).json() == []
    assert (await client.delete("/regulars/haircut", headers=headers)).status_code == 404
    assert (await client.get("/regulars")).status_code == 401


async def test_planner_is_told_about_regulars(client, monkeypatch):
    import app.agents.planner as planner

    calls = []

    async def fake(system, user, **_):
        calls.append(user)
        return {"goal": "x", "steps": []}
    monkeypatch.setattr(planner, "complete_json", fake)
    user, _ = await make_user(client)
    await _book(user["id"], "High Altitude Barbershop", time="10am")

    await planner.plan_task("book my usual haircut", user["id"])
    assert '"haircut": "High Altitude Barbershop, usually 10am"' in calls[0]
    assert "use_regular" in planner.PLANNER_PROMPT


# ── Calling the regular first ─────────────────────────────────────────────────

BOOK_HAIRCUT = {"steps": [
    {"tool": "search_places", "params": {"query": "barber"}},
    {"tool": "check_calendar", "params": {"date": "2026-12-15", "time_range": "afternoon"}},
    {"tool": "call_business", "params": {"service": "haircut", "date": "2026-12-15", "time": "afternoon"}},
    {"tool": "add_to_calendar", "params": {}},
]}

USUAL_HAIRCUT = {"steps": [
    {"tool": "check_calendar", "params": {"date": "2026-12-15"}},
    {"tool": "call_business", "params": {"service": "haircut", "date": "2026-12-15", "use_regular": True}},
    {"tool": "add_to_calendar", "params": {}},
]}


@pytest.fixture
def places(monkeypatch):
    """search_places finds two barbers with numbers, one of them the user's regular."""
    async def search(params):
        found = [{"name": "Throne Barbers", "phone_number": "+14165550111", "address": "9 King St"},
                 {"name": "High Altitude Barbershop", "phone_number": "+1 (416) 555-0100", "address": "1 Main St"},
                 {"name": "Fade Factory", "phone_number": "+14165550122", "address": "5 Bay St"}]
        return {"status": "success", "results": found, "top_pick": found[0]}
    monkeypatch.setitem(executor.TOOLS, "search_places", search)


async def test_booking_calls_the_regular_first_and_keeps_search_as_backup(client, places):
    user, _ = await make_user(client)
    await _book(user["id"], "High Altitude Barbershop")

    result = await execute_plan(BOOK_HAIRCUT, user_id=user["id"])
    call = result["results"][2]["output"]
    assert call["business"] == "High Altitude Barbershop" and call["simulated"]
    assert result["facts"]["phone_number"] == "+14165550100"
    # The regular isn't listed twice, the other places are the fallbacks.
    assert [a["name"] for a in result["facts"]["alternatives"]] == ["Throne Barbers", "Fade Factory"]


async def test_without_a_regular_the_top_search_result_is_called(client, places):
    user, _ = await make_user(client)
    result = await execute_plan(BOOK_HAIRCUT, user_id=user["id"])
    assert result["results"][2]["output"]["business"] == "Throne Barbers"


async def test_usual_rebooks_the_regular_at_the_usual_time_without_searching(client):
    user, _ = await make_user(client)
    await _book(user["id"], "High Altitude Barbershop", time="10am")

    result = await execute_plan(USUAL_HAIRCUT, user_id=user["id"])
    assert [r["status"] for r in result["results"]] == ["completed", "completed", "completed"]
    calendar, call, _ = (r["output"] for r in result["results"])
    assert calendar["time_range"] == "10am"
    assert call["business"] == "High Altitude Barbershop" and call["booked_time"] == "10am"
    assert "book a haircut on Tue Dec 15, 10am" in call["message"]


async def test_usual_with_a_time_keeps_the_time_given(client):
    user, _ = await make_user(client)
    await _book(user["id"], "High Altitude Barbershop", time="10am")
    plan = {"steps": [{"tool": "call_business", "params": {"service": "haircut", "date": "2026-12-15",
                                                           "time": "4pm", "use_regular": True}}]}
    call = (await execute_plan(plan, user_id=user["id"]))["results"][0]["output"]
    assert call["business"] == "High Altitude Barbershop" and call["booked_time"] == "4pm"


async def test_usual_without_a_regular_says_so_and_books_nothing(client):
    user, _ = await make_user(client)
    result = await execute_plan(USUAL_HAIRCUT, user_id=user["id"])
    assert [r["status"] for r in result["results"]] == ["completed", "skipped", "skipped"]
    assert "don't know your usual place for haircut" in result["results"][1]["output"]["message"]


async def test_regular_is_not_used_when_the_plan_names_a_business_or_opts_out(client, places):
    user, _ = await make_user(client)
    await _book(user["id"], "High Altitude Barbershop")

    named = {"steps": [{"tool": "call_business", "params": {"service": "haircut", "business_name": "Throne Barbers",
                                                            "phone_number": "+14165550111"}}]}
    assert (await execute_plan(named, user_id=user["id"]))["results"][0]["output"]["business"] == "Throne Barbers"

    opt_out = {"steps": [BOOK_HAIRCUT["steps"][0], {"tool": "call_business",
                                                    "params": {"service": "haircut", "use_regular": False}}]}
    assert (await execute_plan(opt_out, user_id=user["id"]))["results"][1]["output"]["business"] == "Throne Barbers"


async def test_restaurant_tables_only_use_the_regular_when_asked(client, places):
    user, _ = await make_user(client)
    await _book(user["id"], "Pai", service="table", kind="reservation", party_size=2)

    dinner = {"steps": [BOOK_HAIRCUT["steps"][0], {"tool": "call_business", "params": {"service": "table"}}]}
    assert (await execute_plan(dinner, user_id=user["id"]))["results"][1]["output"]["business"] == "Throne Barbers"

    usual = {"steps": [{"tool": "call_business", "params": {"service": "table", "use_regular": True}}]}
    assert (await execute_plan(usual, user_id=user["id"]))["results"][0]["output"]["business"] == "Pai"


async def test_approval_card_names_the_regular(client, places, monkeypatch):
    for key, value in {"TWILIO_ACCOUNT_SID": "AC1", "TWILIO_AUTH_TOKEN": "token", "TWILIO_PHONE_NUMBER": "+15550001111",
                       "TEST_BUSINESS_PHONE": "+15559998888"}.items():
        monkeypatch.setattr(settings, key, value)
    user, _ = await make_user(client)
    await _book(user["id"], "High Altitude Barbershop")

    paused = await execute_plan(BOOK_HAIRCUT, user_id=user["id"])
    assert paused["status"] == "awaiting_approval"
    card = paused["results"][2]["output"]
    assert card["regular"] is True
    assert card["message"] == "Call your regular, High Altitude Barbershop, to book a haircut on Tue Dec 15, afternoon"
    assert card["alternatives"] == ["Throne Barbers", "Fade Factory"][: settings.MAX_CALL_ATTEMPTS - 1]
