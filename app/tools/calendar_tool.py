"""check_calendar / add_to_calendar, Google Calendar.

Credentials, in order of preference:
1. The user's own Google account (refresh token saved at Google sign-in) → their primary calendar.
2. The shared service account (GOOGLE_CALENDAR_CREDENTIALS + GOOGLE_CALENDAR_ID).
3. Neither → simulated results, clearly marked.
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import Booking, User
from app.tools.timeparse import parse_date, parse_time, time_window, tz

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar"]


async def _user_refresh_token(user_id: str | None) -> str | None:
    if not user_id or not settings.google_oauth_configured:
        return None
    try:
        async with AsyncSessionLocal() as db:
            user = await db.get(User, uuid.UUID(str(user_id)))
            return user.google_refresh_token if user else None
    except (ValueError, TypeError):
        return None


async def _calendar(user_id: str | None) -> tuple[Any, str, str] | None:
    """(service, calendar_id, source) or None when no calendar is configured."""
    from googleapiclient.discovery import build

    refresh_token = await _user_refresh_token(user_id)
    if refresh_token:
        from google.oauth2.credentials import Credentials

        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            client_id=settings.GOOGLE_CLIENT_ID,
            client_secret=settings.GOOGLE_CLIENT_SECRET,
            token_uri="https://oauth2.googleapis.com/token",
            scopes=SCOPES,
        )
        return build("calendar", "v3", credentials=creds, cache_discovery=False), "primary", "google_account"

    if settings.service_calendar_configured:
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_info(
            json.loads(settings.GOOGLE_CALENDAR_CREDENTIALS), scopes=SCOPES
        )
        return build("calendar", "v3", credentials=creds, cache_discovery=False), settings.GOOGLE_CALENDAR_ID, "service_account"

    return None


def _event_bounds(event: dict) -> tuple[datetime, datetime]:
    def parse(part: dict) -> datetime:
        if "dateTime" in part:
            return datetime.fromisoformat(part["dateTime"].replace("Z", "+00:00"))
        # All-day event
        return datetime.fromisoformat(part["date"]).replace(tzinfo=tz())
    return parse(event["start"]), parse(event["end"])


async def _booked_slots(user_id: str | None, day, window_start: datetime, window_end: datetime,
                        with_events: bool, skip_id: str | None) -> list[dict]:
    """Jarvis's own confirmed bookings that overlap the window, as busy slots.

    With a calendar connected, bookings that already have an event there are skipped
    (`with_events=False`) so they aren't counted twice.
    """
    if not user_id:
        return []
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Booking).where(
            Booking.user_id == str(user_id), Booking.status == "confirmed", Booking.date == day.isoformat(),
        ))).scalars().all()
    busy = []
    for booking in rows:
        if str(booking.id) == str(skip_id or "") or (booking.calendar_event_id and not with_events):
            continue
        start = datetime.combine(day, parse_time(booking.time), tzinfo=tz())
        end = start + timedelta(minutes=90 if booking.kind == "reservation" else 60)
        if start < window_end and end > window_start:
            busy.append({"title": f"{booking.service.capitalize()} at {booking.business_name}",
                         "start": start.isoformat(), "end": end.isoformat(), "source": "jarvis"})
    return busy


async def check_calendar(params: dict) -> dict:
    window_label = params.get("time_range") or params.get("time") or params.get("time_preference") or ""
    try:
        day = parse_date(params.get("date"))
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    start_t, end_t = time_window(window_label)
    window_start = datetime.combine(day, start_t, tzinfo=tz())
    window_end = datetime.combine(day, end_t, tzinfo=tz())
    window_text = f"{day.isoformat()} {start_t:%H:%M}–{end_t:%H:%M}"

    calendar = await _calendar(params.get("user_id"))
    if calendar is None:
        # No calendar to read, but Jarvis knows what it booked itself.
        booked = await _booked_slots(params.get("user_id"), day, window_start, window_end,
                                     with_events=True, skip_id=params.get("booking_id"))
        message = (f"{len(booked)} Jarvis booking(s) during {window_text}" if booked
                   else f"Assumed free on {window_text}, connect Google Calendar for real availability")
        return {
            "status": "success", "simulated": True, "available": not booked,
            "date": day.isoformat(), "time_range": window_label or "day", "busy_slots": booked,
            "message": message,
        }

    service, calendar_id, source = calendar
    try:
        result = await asyncio.to_thread(
            lambda: service.events().list(
                calendarId=calendar_id,
                timeMin=window_start.isoformat(),
                timeMax=window_end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
            ).execute()
        )
    except Exception as exc:
        logger.error("Calendar check failed: %s", exc)
        return {"status": "error", "message": f"Could not read the calendar: {exc}"}

    busy = []
    for event in result.get("items", []):
        if event.get("transparency") == "transparent" or event.get("status") == "cancelled":
            continue
        start, end = _event_bounds(event)
        busy.append({"title": event.get("summary", "Busy"), "start": start.isoformat(), "end": end.isoformat()})
    busy += await _booked_slots(params.get("user_id"), day, window_start, window_end,
                                with_events=False, skip_id=params.get("booking_id"))

    return {
        "status": "success",
        "available": not busy,
        "date": day.isoformat(),
        "time_range": window_label or "day",
        "busy_slots": busy,
        "calendar": source,
        "message": f"Free on {window_text}" if not busy else f"{len(busy)} event(s) during {window_text}",
    }


async def add_to_calendar(params: dict) -> dict:
    business = params.get("business_name") or params.get("name") or ""
    service = params.get("service") or ""
    title = params.get("title") or (service.title() if service else "Appointment")
    if business and business.lower() not in title.lower():
        title = f"{title} at {business}"

    try:
        day = parse_date(params.get("date"))
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    at = parse_time(params.get("booked_time") or params.get("time") or params.get("time_preference"))
    start = datetime.combine(day, at, tzinfo=tz())
    end = start + timedelta(minutes=int(params.get("duration_minutes") or 60))

    calendar = None if params.get("simulate") else await _calendar(params.get("user_id"))
    if calendar is None:
        return {
            "status": "created", "simulated": True, "title": title, "start": start.isoformat(),
            "message": f"Would add '{title}' on {start:%a %b %d at %H:%M}, connect Google Calendar to save it",
        }

    service_client, calendar_id, source = calendar
    body = {
        "summary": title,
        "location": params.get("address") or None,
        "description": event_description(None),
        "start": {"dateTime": start.isoformat(), "timeZone": settings.TIMEZONE},
        "end":   {"dateTime": end.isoformat(),   "timeZone": settings.TIMEZONE},
        # Free reminders from Google: a pop-up an hour before and an email the day before.
        "reminders": {"useDefault": False, "overrides": [
            {"method": "popup", "minutes": 60},
            {"method": "email", "minutes": 24 * 60},
        ]},
    }
    try:
        created = await asyncio.to_thread(
            lambda: service_client.events().insert(calendarId=calendar_id, body=body).execute()
        )
    except Exception as exc:
        logger.error("Calendar insert failed: %s", exc)
        return {"status": "error", "message": f"Could not add the event: {exc}"}

    return {
        "status": "created",
        "event_id": created.get("id"),
        "title": title,
        "start": start.isoformat(),
        "link": created.get("htmlLink"),
        "calendar": source,
        "message": f"Added '{title}' on {start:%a %b %d at %H:%M}",
    }


async def move_event(user_id: str | None, event_id: str, date: str, time: str, minutes: int = 60) -> dict:
    """Move an existing event to a new date and time (after a reschedule)."""
    calendar = await _calendar(user_id)
    if calendar is None:
        return {"status": "skipped", "message": "No calendar connected"}
    service, calendar_id, _ = calendar
    try:
        start = datetime.combine(parse_date(date), parse_time(time), tzinfo=tz())
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    body = {
        "start": {"dateTime": start.isoformat(), "timeZone": settings.TIMEZONE},
        "end": {"dateTime": (start + timedelta(minutes=minutes)).isoformat(), "timeZone": settings.TIMEZONE},
    }
    try:
        updated = await asyncio.to_thread(
            lambda: service.events().patch(calendarId=calendar_id, eventId=event_id, body=body).execute()
        )
    except Exception as exc:
        logger.error("Calendar move failed: %s", exc)
        return {"status": "error", "message": f"Could not move the event: {exc}"}
    return {"status": "moved", "start": start.isoformat(), "link": updated.get("htmlLink"),
            "message": f"Moved to {start:%a %b %d at %H:%M}"}


def event_description(notes: str | None) -> str:
    return f"Booked by Jarvis\nNote: {notes}" if notes else "Booked by Jarvis"


async def set_event_notes(user_id: str | None, event_id: str, notes: str | None) -> dict:
    """Put the user's note on the event Jarvis added for a booking."""
    calendar = await _calendar(user_id)
    if calendar is None:
        return {"status": "skipped", "message": "No calendar connected"}
    service, calendar_id, _ = calendar
    body = {"description": event_description(notes)}
    try:
        await asyncio.to_thread(
            lambda: service.events().patch(calendarId=calendar_id, eventId=event_id, body=body).execute()
        )
    except Exception as exc:
        logger.error("Calendar note update failed: %s", exc)
        return {"status": "error", "message": f"Could not update the event: {exc}"}
    return {"status": "updated", "message": "Note added to your calendar"}


async def delete_event(user_id: str | None, event_id: str) -> dict:
    """Remove an event (after a cancellation)."""
    calendar = await _calendar(user_id)
    if calendar is None:
        return {"status": "skipped", "message": "No calendar connected"}
    service, calendar_id, _ = calendar
    try:
        await asyncio.to_thread(lambda: service.events().delete(calendarId=calendar_id, eventId=event_id).execute())
    except Exception as exc:
        logger.error("Calendar delete failed: %s", exc)
        return {"status": "error", "message": f"Could not remove the event: {exc}"}
    return {"status": "deleted", "message": "Removed from your calendar"}
