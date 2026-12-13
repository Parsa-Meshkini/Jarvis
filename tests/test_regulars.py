"""Regulars: the places a user keeps booking, remembered per service."""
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
