from datetime import timedelta

from app.database import AsyncSessionLocal
from app.models import Booking
from app.tools import calendar_tool
from app.tools.calendar_tool import check_calendar
from app.tools.timeparse import now


def _day(offset=2) -> str:
    return (now().date() + timedelta(days=offset)).isoformat()


async def _book(**fields) -> str:
    async with AsyncSessionLocal() as db:
        booking = Booking(**{"user_id": "ada", "business_name": "Fade Bros", "service": "haircut",
                             "date": _day(), "time": "3pm", **fields})
        db.add(booking)
        await db.commit()
        return str(booking.id)


async def test_without_a_calendar_jarvis_bookings_still_count():
    await _book()
    busy = await check_calendar({"user_id": "ada", "date": _day(), "time_range": "afternoon"})
    assert busy["available"] is False and busy["simulated"] is True
    assert busy["busy_slots"][0]["title"] == "Haircut at Fade Bros"
    assert "1 Jarvis booking" in busy["message"]

    # A different window, day or person is free.
    assert (await check_calendar({"user_id": "ada", "date": _day(), "time_range": "morning"}))["available"] is True
    assert (await check_calendar({"user_id": "ada", "date": _day(3), "time_range": "afternoon"}))["available"] is True
    assert (await check_calendar({"user_id": "grace", "date": _day(), "time_range": "afternoon"}))["available"] is True


async def test_cancelled_bookings_and_the_one_being_moved_dont_count():
    await _book(status="cancelled")
    moving = await _book(time="4pm")
    free = await check_calendar({"user_id": "ada", "date": _day(), "time_range": "afternoon", "booking_id": moving})
    assert free["available"] is True


async def test_with_a_calendar_bookings_already_in_it_are_not_doubled(monkeypatch):
    class Events:
        def list(self, **_):
            return self

        def execute(self):
            return {"items": []}

    class Service:
        def events(self):
            return Events()

    async def connected(user_id):
        return Service(), "primary", "google"
    monkeypatch.setattr(calendar_tool, "_calendar", connected)

    await _book(calendar_event_id="evt-1")  # already in Google Calendar, which says free
    assert (await check_calendar({"user_id": "ada", "date": _day(), "time_range": "afternoon"}))["available"] is True
    await _book(time="2pm")  # adding it to the calendar failed, so only Jarvis knows
    busy = await check_calendar({"user_id": "ada", "date": _day(), "time_range": "afternoon"})
    assert busy["available"] is False and len(busy["busy_slots"]) == 1
