"""The Google Calendar paths of calendar_tool, against a fake Calendar API client."""
import json
import uuid

import pytest

from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import User
from app.tools import calendar_tool
from app.tools.calendar_tool import add_to_calendar, check_calendar, delete_event, move_event
from tests.conftest import make_user


class FakeCalendar:
    """Records calls to service.events().<method>(...).execute(); can be told to fail."""

    def __init__(self, items=None, fail=False):
        self.items, self.fail, self.calls = items or [], fail, []

    def events(self):
        return self

    def _call(self, method, result):
        def make(**kwargs):
            self.calls.append((method, kwargs))
            outer = self

            class Request:
                def execute(self):
                    if outer.fail:
                        raise RuntimeError("Google said no")
                    return result
            return Request()
        return make

    def __getattr__(self, method):
        results = {"list": {"items": self.items}, "insert": {"id": "evt-1", "htmlLink": "https://cal/evt-1"},
                   "patch": {"htmlLink": "https://cal/evt-1"}, "delete": {}}
        if method in results:
            return self._call(method, results[method])
        raise AttributeError(method)


@pytest.fixture
def calendar(monkeypatch):
    fake = FakeCalendar()

    async def connected(user_id):
        return fake, "primary", "google_account"
    monkeypatch.setattr(calendar_tool, "_calendar", connected)
    return fake


async def test_busy_slots_skip_free_and_cancelled_events_and_read_all_day_ones(calendar):
    calendar.items = [
        {"summary": "Standup", "start": {"dateTime": "2026-12-15T14:00:00-05:00"},
         "end": {"dateTime": "2026-12-15T14:30:00-05:00"}},
        {"summary": "Focus (free)", "transparency": "transparent",
         "start": {"dateTime": "2026-12-15T15:00:00Z"}, "end": {"dateTime": "2026-12-15T16:00:00Z"}},
        {"summary": "Gone", "status": "cancelled",
         "start": {"dateTime": "2026-12-15T15:00:00Z"}, "end": {"dateTime": "2026-12-15T16:00:00Z"}},
        {"summary": "Holiday", "start": {"date": "2026-12-15"}, "end": {"date": "2026-12-16"}},
    ]
    result = await check_calendar({"date": "2026-12-15", "time_range": "afternoon"})
    assert result["available"] is False and result["calendar"] == "google_account"
    assert [b["title"] for b in result["busy_slots"]] == ["Standup", "Holiday"]
    assert result["busy_slots"][1]["start"].startswith("2026-12-15T00:00:00")
    assert calendar.calls[0][1]["singleEvents"] is True


async def test_add_event_with_reminders(calendar):
    result = await add_to_calendar({"service": "haircut", "business_name": "Fade Bros", "address": "12 Queen St W",
                                    "date": "2026-12-15", "booked_time": "3pm", "duration_minutes": 45})
    assert result["status"] == "created" and result["event_id"] == "evt-1" and result["link"] == "https://cal/evt-1"
    body = calendar.calls[0][1]["body"]
    assert body["summary"] == "Haircut at Fade Bros" and body["location"] == "12 Queen St W"
    assert body["start"]["dateTime"].startswith("2026-12-15T15:00") and body["end"]["dateTime"].startswith("2026-12-15T15:45")
    assert {"method": "popup", "minutes": 60} in body["reminders"]["overrides"]


async def test_simulated_bookings_never_touch_the_calendar(calendar):
    result = await add_to_calendar({"service": "haircut", "date": "2026-12-15", "time": "3pm", "simulate": True})
    assert result["simulated"] is True and calendar.calls == []


async def test_move_and_delete(calendar):
    moved = await move_event("u1", "evt-1", "2026-12-18", "5pm", minutes=30)
    assert moved["status"] == "moved" and moved["message"] == "Moved to Fri Dec 18 at 17:00"
    method, kwargs = calendar.calls[0]
    assert method == "patch" and kwargs["eventId"] == "evt-1"
    assert kwargs["body"]["end"]["dateTime"].startswith("2026-12-18T17:30")

    assert (await delete_event("u1", "evt-1"))["status"] == "deleted"
    assert calendar.calls[1][0] == "delete"


async def test_google_errors_are_reported_not_raised(calendar):
    calendar.fail = True
    assert (await check_calendar({"date": "2026-12-15"}))["status"] == "error"
    assert "Could not add the event" in (await add_to_calendar({"date": "2026-12-15", "time": "3pm"}))["message"]
    assert "Could not move" in (await move_event("u1", "e", "2026-12-18", "5pm"))["message"]
    assert "Could not remove" in (await delete_event("u1", "e"))["message"]


async def test_bad_dates_are_errors(calendar):
    assert (await add_to_calendar({"date": "someday"}))["status"] == "error"
    assert (await move_event("u1", "e", "someday", "5pm"))["status"] == "error"


async def test_nothing_connected(monkeypatch):
    async def none(user_id):
        return None
    monkeypatch.setattr(calendar_tool, "_calendar", none)
    assert (await move_event("u1", "e", "2026-12-18", "5pm"))["status"] == "skipped"
    assert (await delete_event("u1", "e"))["status"] == "skipped"


async def test_which_calendar_is_used(client, monkeypatch):
    from google.oauth2 import credentials as user_creds
    from google.oauth2 import service_account

    built = []
    monkeypatch.setattr("googleapiclient.discovery.build",
                        lambda *a, credentials=None, **k: built.append(credentials) or "svc")
    loaded = []
    monkeypatch.setattr(service_account.Credentials, "from_service_account_info",
                        classmethod(lambda cls, info, scopes=None: loaded.append((info, scopes)) or "service-creds"))

    # Nothing configured.
    assert await calendar_tool._calendar(None) is None

    # A shared service-account calendar.
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CREDENTIALS", json.dumps({"client_email": "jarvis@example.com"}))
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_ID", "shared@group.calendar.google.com")
    assert await calendar_tool._calendar(None) == ("svc", "shared@group.calendar.google.com", "service_account")
    assert loaded == [({"client_email": "jarvis@example.com"}, calendar_tool.SCOPES)]

    # A user who connected Google wins over the shared calendar.
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "secret")
    user, _ = await make_user(client)
    async with AsyncSessionLocal() as db:
        (await db.get(User, uuid.UUID(user["id"]))).google_refresh_token = "refresh"
        await db.commit()
    assert await calendar_tool._calendar(user["id"]) == ("svc", "primary", "google_account")
    assert isinstance(built[-1], user_creds.Credentials) and built[-1].refresh_token == "refresh"
    # A bad user id falls back to the shared calendar.
    assert await calendar_tool._calendar("not-a-uuid") == ("svc", "shared@group.calendar.google.com", "service_account")


async def test_booking_note_is_copied_to_the_calendar_event(client, calendar):
    from app.services import bookings

    user, headers = await make_user(client)
    booking = await bookings.record_booking({"user_id": user["id"], "business_name": "Smile Dental",
                                             "service": "cleaning", "date": "2026-12-21", "booked_time": "10am"},
                                            calendar_event_id="evt-9")
    res = await client.put(f"/bookings/{booking.id}/notes", json={"notes": "Bring insurance card"}, headers=headers)
    assert res.json()["calendar_updated"] is True
    method, kwargs = calendar.calls[-1]
    assert method == "patch" and kwargs["eventId"] == "evt-9"
    assert kwargs["body"] == {"description": "Booked by Jarvis\nNote: Bring insurance card"}

    # Clearing the note clears it in the calendar too.
    await client.put(f"/bookings/{booking.id}/notes", json={"notes": ""}, headers=headers)
    assert calendar.calls[-1][1]["body"] == {"description": "Booked by Jarvis"}


async def test_note_is_saved_even_if_the_calendar_fails(client, calendar):
    from app.services import bookings

    user, headers = await make_user(client)
    booking = await bookings.record_booking({"user_id": user["id"], "business_name": "Smile Dental",
                                             "service": "cleaning", "date": "2026-12-21", "booked_time": "10am"},
                                            calendar_event_id="evt-9")
    calendar.fail = True
    res = await client.put(f"/bookings/{booking.id}/notes", json={"notes": "Bring insurance card"}, headers=headers)
    assert res.status_code == 200 and res.json()["notes"] == "Bring insurance card"
    assert res.json()["calendar_updated"] is False


async def test_bookings_without_an_event_dont_touch_the_calendar(client, calendar):
    from app.services import bookings

    user, headers = await make_user(client)
    booking = await bookings.record_booking({"user_id": user["id"], "business_name": "Smile Dental",
                                             "service": "cleaning", "date": "2026-12-21", "booked_time": "10am"},
                                            calendar_event_id=None)
    res = await client.put(f"/bookings/{booking.id}/notes", json={"notes": "hi"}, headers=headers)
    assert "calendar_updated" not in res.json() and calendar.calls == []
