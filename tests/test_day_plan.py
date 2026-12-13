from datetime import time

import httpx
import pytest
import respx
import twilio.rest

from app.agents.executor import execute_plan
from app.core.config import settings
from app.services.task_runner import finish_call
from app.tools import day_planner
from app.tools.day_planner import plan_day, stop_window
from app.tools.travel import ROUTE_MATRIX, estimate, travel_matrix, travel_mode
from tests.test_tasks import fake_llm, run_command  # noqa: F401  (fixture)
from tests.test_tools import FakeTwilio

QUEEN = {"address": "1 Queen St W, Toronto", "location": {"lat": 43.6525, "lng": -79.3817}}
KING = {"address": "200 King St W, Toronto", "location": {"lat": 43.6466, "lng": -79.3871}}


# ── travel ────────────────────────────────────────────────────────────────────

def test_travel_mode_understands_everyday_words():
    assert travel_mode("walking") == "walk"
    assert travel_mode("TTC") == "transit"
    assert travel_mode("hovercraft") == "drive"
    assert travel_mode(None) == "drive"


def test_estimates_are_marked():
    straight = estimate(QUEEN, KING)
    assert straight["estimated"] and straight["source"] == "straight_line"
    assert 0.8 < straight["km"] < 1.2 and 1 <= straight["minutes"] <= 5
    assert estimate(QUEEN, KING, "walk")["minutes"] > straight["minutes"]
    flat = estimate({"address": "somewhere"}, {"address": "elsewhere"})
    assert flat == {"minutes": 15, "km": None, "estimated": True, "source": "flat"}


async def test_travel_without_maps_key_is_estimated():
    matrix = await travel_matrix([QUEEN, KING])
    assert matrix[0][0]["minutes"] == 0
    assert matrix[0][1]["estimated"] and matrix[1][0]["source"] == "straight_line"


async def test_travel_uses_routes_api(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_MAPS_API_KEY", "key")
    with respx.mock:
        route = respx.post(ROUTE_MATRIX).mock(return_value=httpx.Response(200, json=[
            {"originIndex": 0, "destinationIndex": 1, "duration": "420s", "distanceMeters": 1900,
             "condition": "ROUTE_EXISTS"},
            {"originIndex": 1, "destinationIndex": 0, "condition": "ROUTE_NOT_FOUND"},
            {"originIndex": 0, "destinationIndex": 0, "duration": "0s", "distanceMeters": 0,
             "condition": "ROUTE_EXISTS"},
        ]))
        matrix = await travel_matrix([QUEEN, KING], "drive")
    request = route.calls[0].request
    assert request.headers["X-Goog-Api-Key"] == "key"
    sent = httpx.Response(200, content=request.content).json()
    assert sent["travelMode"] == "DRIVE" and sent["routingPreference"] == "TRAFFIC_UNAWARE"
    assert sent["origins"][0]["waypoint"]["location"]["latLng"] == {"latitude": 43.6525, "longitude": -79.3817}
    assert matrix[0][1] == {"minutes": 7, "km": 1.9, "estimated": False, "source": "routes"}
    # No route for that pair: estimated instead of failing.
    assert matrix[1][0]["estimated"] and matrix[1][0]["source"] == "straight_line"


async def test_travel_falls_back_when_routes_api_is_off(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_MAPS_API_KEY", "key")
    with respx.mock:
        respx.post(ROUTE_MATRIX).mock(return_value=httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}}))
        matrix = await travel_matrix([QUEEN, KING], "walk")
    assert matrix[0][1]["estimated"] and matrix[0][1]["source"] == "straight_line"


# ── plan_day ──────────────────────────────────────────────────────────────────

SATURDAY = "2026-12-19"
STOPS = [
    {"label": "haircut", "query": "barber", "when": "morning", "duration_minutes": 45, "book": True,
     "service": "haircut"},
    {"label": "lunch", "query": "lunch", "when": "lunch", "duration_minutes": 60, "book": True,
     "service": "table", "party_size": 2, "near": "haircut"},
    {"label": "dry cleaning", "query": "dry cleaner", "when": "before 17:00", "duration_minutes": 10},
]


@pytest.mark.parametrize("when, expected", [
    ("morning", (time(8), time(12), False)),
    ("lunch", (time(11, 30), time(14), False)),
    ("before 5", (time(9), time(17), False)),
    ("before 17:00", (time(9), time(17), False)),
    ("after 2pm", (time(14), time(21), False)),
    ("12:00-13:30", (time(12), time(13, 30), False)),
    ("11-1", (time(11), time(13), False)),
    ("at 3pm", (time(15), time(21), True)),
    ("", (time(9), time(21), False)),
    ("whenever", (time(9), time(21), False)),
])
def test_stop_windows(when, expected):
    assert stop_window(when) == expected


async def test_plan_day_in_simulated_mode():
    out = await plan_day({"date": SATURDAY, "location": "Toronto", "stops": STOPS})
    assert out["status"] == "success" and out["simulated"] and out["travel_estimated"]
    assert out["calendar_simulated"] is True
    legs = out["itinerary"]
    assert [leg["stop"] for leg in legs] == ["haircut", "lunch", "dry cleaning"]
    # The haircut moves up to just before lunch instead of leaving a gap after 9am.
    assert [(leg["start"], leg["end"]) for leg in legs] == [("10:30", "11:15"), ("11:30", "12:30"), ("12:45", "12:55")]
    assert [leg["travel_minutes"] for leg in legs] == [None, 15, 15]
    assert all(leg["fits"] for leg in legs)
    assert legs[0]["name"] == "Sample Barber Co." and legs[0]["book"] and not legs[2]["book"]
    assert out["message"] == "Planned 3 stops on Sat Dec 19, 10:30 to 12:55, travel times are estimates"


def _places(*names_and_points):
    return {"status": "success", "results": [
        {"name": name, "address": f"{name} address", "phone_number": "+14165550100", "location": point}
        for name, point in names_and_points]}


async def test_plan_day_orders_stops_to_save_travel(monkeypatch):
    # A and C are next door to each other, B is across town: A, C, B beats the order the user gave.
    points = {"a": {"lat": 43.65, "lng": -79.38}, "b": {"lat": 43.78, "lng": -79.20},
              "c": {"lat": 43.651, "lng": -79.381}}

    async def search(params):
        return _places((params["query"].upper(), points[params["query"]]))
    monkeypatch.setattr(day_planner, "search_places", search)
    out = await plan_day({"date": SATURDAY, "location": "Toronto", "stops": [
        {"query": "a"}, {"query": "b"}, {"query": "c"}]})
    assert [leg["stop"] for leg in out["itinerary"]] == ["a", "c", "b"]
    assert out["itinerary"][1]["travel_minutes"] < 5 and out["itinerary"][0]["travel_minutes"] is None


async def test_plan_day_works_around_the_calendar(monkeypatch):
    async def calendar(params):
        return {"status": "success", "available": False, "busy_slots": [
            {"title": "Dentist", "start": f"{SATURDAY}T10:00:00-05:00", "end": f"{SATURDAY}T11:30:00-05:00"}]}
    monkeypatch.setattr(day_planner, "check_calendar", calendar)
    out = await plan_day({"date": SATURDAY, "location": "Toronto", "stops": [
        {"label": "haircut", "query": "barber", "when": "10:00", "duration_minutes": 45, "book": True},
        {"label": "groceries", "query": "grocery store", "when": "morning", "duration_minutes": 30}]})
    haircut = next(leg for leg in out["itinerary"] if leg["stop"] == "haircut")
    assert haircut["start"] == "11:30" and not haircut["fits"]
    assert "Doesn't fit" in haircut["note"] and "haircut" in out["message"]
    groceries = next(leg for leg in out["itinerary"] if leg["stop"] == "groceries")
    assert groceries["fits"] and groceries["end"] <= "10:00"


async def test_plan_day_needs_stops():
    out = await plan_day({"date": SATURDAY, "stops": []})
    assert out["status"] == "error"


# ── running a day plan ────────────────────────────────────────────────────────

DAY_PLAN = {
    "goal": "Plan Saturday: haircut, lunch nearby, dry cleaning",
    "steps": [
        {"tool": "plan_day", "reason": "build the itinerary",
         "params": {"date": SATURDAY, "location": "Toronto", "stops": STOPS}},
        {"tool": "call_business", "reason": "book the haircut", "params": {"stop": "haircut", "service": "haircut"}},
        {"tool": "add_to_calendar", "reason": "save it", "params": {"stop": "haircut", "title": "Haircut"}},
        {"tool": "call_business", "reason": "book lunch",
         "params": {"stop": "lunch", "service": "table", "party_size": 2}},
        {"tool": "add_to_calendar", "reason": "save it", "params": {"stop": "Lunch", "title": "Lunch"}},
    ],
}


async def test_each_stop_books_its_own_slot():
    result = await execute_plan(DAY_PLAN, user_id=None)
    assert result["status"] == "completed"
    plan, haircut, haircut_cal, lunch, lunch_cal = (r["output"] for r in result["results"])
    assert haircut["business"] == "Sample Barber Co." and haircut["stop"] == "haircut"
    assert "book a haircut on Sat Dec 19, 10:30am" in haircut["message"]
    assert lunch["business"] == "Sample Lunch Co."
    assert "reserve a table for 2 on Sat Dec 19, 11:30am" in lunch["message"]
    assert haircut_cal["title"] == "Haircut at Sample Barber Co." and "T10:30" in haircut_cal["start"]
    assert lunch_cal["title"] == "Lunch at Sample Lunch Co." and "T11:30" in lunch_cal["start"]
    assert result["summary"].startswith("Planned 3 stops on Sat Dec 19")
    # Each stop keeps its own call outcome.
    assert result["facts"]["legs"]["haircut"]["call_status"] == "booked"
    assert "call_status" not in result["facts"]


async def test_day_plan_stops_use_their_own_places_not_a_regular(client):
    from app.services import bookings
    from tests.conftest import make_user

    user, _ = await make_user(client)
    await bookings.record_booking({"user_id": user["id"], "business_name": "High Altitude Barbershop",
                                   "business_phone": "+14165550100", "service": "haircut", "date": "2026-11-03",
                                   "booked_time": "2pm"}, calendar_event_id=None)
    result = await execute_plan(DAY_PLAN, user_id=user["id"])
    haircut = result["results"][1]["output"]
    assert haircut["business"] == "Sample Barber Co." and "10:30am" in haircut["message"]
    assert not result["facts"].get("regular") and "business_name" not in result["facts"]


async def test_unknown_stop_is_reported():
    plan = {"steps": [DAY_PLAN["steps"][0],
                      {"tool": "call_business", "params": {"stop": "dentist", "service": "cleaning"}}]}
    result = await execute_plan(plan, user_id=None)
    assert result["results"][1]["status"] == "failed"
    assert "no stop called 'dentist'" in result["results"][1]["output"]["message"]


async def test_stop_that_doesnt_fit_is_not_called(monkeypatch):
    async def calendar(params):
        return {"status": "success", "busy_slots": [
            {"title": "Brunch", "start": f"{SATURDAY}T08:00:00-05:00", "end": f"{SATURDAY}T14:00:00-05:00"}]}
    monkeypatch.setattr(day_planner, "check_calendar", calendar)
    result = await execute_plan(DAY_PLAN, user_id=None)
    statuses = [r["status"] for r in result["results"]]
    assert statuses == ["completed", "skipped", "skipped", "skipped", "skipped"]
    assert "doesn't fit the day" in result["results"][1]["output"]["message"]


async def test_day_plan_asks_before_each_call_and_keeps_calendars_apart(client, user, fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "token")
    monkeypatch.setattr(settings, "TWILIO_PHONE_NUMBER", "+15550001111")
    monkeypatch.setattr(settings, "TEST_BUSINESS_PHONE", "+15559998888")
    monkeypatch.setattr(twilio.rest, "Client", FakeTwilio)
    FakeTwilio.placed = []

    fake_llm(DAY_PLAN)
    _, headers = user
    task = await run_command(client, headers, "Saturday: haircut in the morning, lunch nearby, dry cleaning before 5")
    get = lambda: client.get(f"/tasks/{task['task_id']}", headers=headers)  # noqa: E731

    assert task["status"] == "awaiting_approval" and FakeTwilio.placed == []
    assert task["steps"][1]["output"]["message"] == "Call Sample Barber Co. to book a haircut on Sat Dec 19, 10:30am"

    await client.post(f"/tasks/{task['task_id']}/approve", headers=headers)
    task = (await get()).json()
    # The haircut call is out, and the lunch call waits for its own OK.
    assert len(FakeTwilio.placed) == 1
    assert [s["status"] for s in task["steps"]] == ["completed", "completed", "deferred", "awaiting_approval", "pending"]
    assert task["steps"][3]["output"]["message"] == "Call Sample Lunch Co. to reserve a table for 2 on Sat Dec 19, 11:30am"

    await client.post(f"/tasks/{task['task_id']}/approve", headers=headers)
    task = (await get()).json()
    assert len(FakeTwilio.placed) == 2
    assert [s["status"] for s in task["steps"]] == ["completed", "completed", "deferred", "completed", "deferred"]

    # Lunch is booked first: only lunch's calendar step is resolved.
    await finish_call(task["task_id"], 3, outcome={"status": "booked", "booked_time": "11:30am"},
                      calendar_output={"status": "created", "title": "Lunch at Sample Lunch Co."})
    task = (await get()).json()
    assert [s["status"] for s in task["steps"]] == ["completed", "completed", "deferred", "completed", "completed"]
    assert task["steps"][4]["output"]["stop"] == "lunch"

    await finish_call(task["task_id"], 1, outcome={"status": "not_booked", "message": "They're fully booked"})
    task = (await get()).json()
    assert [s["status"] for s in task["steps"]] == ["completed", "failed", "skipped", "completed", "completed"]


def test_planner_knows_plan_day_and_keeps_long_plans():
    import app.agents.planner as planner
    assert "plan_day" in planner._system_prompt()
    steps = [{"tool": "plan_day", "params": {}}] + [
        {"tool": tool, "params": {"stop": f"stop {i}"}} for i in range(4) for tool in ("call_business", "add_to_calendar")]
    assert len(planner._normalise({"goal": "day", "steps": steps})["steps"]) == 9
