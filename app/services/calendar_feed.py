"""A private iCalendar (.ics) feed of the user's bookings.

Calendar apps (Apple Calendar, Outlook, Google "From URL") subscribe to a URL
and can't send a bearer token, so the URL itself carries a random secret.
The user can reset it, which breaks the old link.
"""
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import Booking, User
from app.tools.timeparse import now, parse_date, parse_time, tz

# Past bookings shown in the feed, so a subscribed calendar keeps recent history.
PAST_DAYS = 30
EVENT_MINUTES = 60


def new_token() -> str:
    return secrets.token_urlsafe(32)


async def user_for_token(token: str) -> User | None:
    if not token or len(token) > 64:
        return None
    async with AsyncSessionLocal() as db:
        return await db.scalar(select(User).where(User.calendar_feed_token == token))


def _escape(value: str) -> str:
    return (value.replace("\\", "\\\\").replace(";", "\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """RFC 5545: lines longer than 75 octets continue on the next line after a space."""
    data = line.encode()
    if len(data) <= 75:
        return line
    parts, start = [], 0
    while start < len(data):
        end = min(start + (75 if not parts else 74), len(data))
        while end < len(data) and (data[end] & 0xC0) == 0x80:  # don't split a UTF-8 character
            end -= 1
        parts.append(data[start:end].decode())
        start = end
    return "\r\n ".join(parts)


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _event(booking: Booking, stamp: str) -> list[str]:
    start = datetime.combine(parse_date(booking.date), parse_time(booking.time), tzinfo=tz())
    title = f"{booking.service.capitalize()} at {booking.business_name}"
    if booking.kind == "reservation" and booking.party_size:
        title = f"Table for {booking.party_size} at {booking.business_name}"
    notes = [f"Booked by Jarvis for {booking.time}."]
    if booking.business_phone:
        notes.append(f"Phone: {booking.business_phone}")
    if booking.notes:
        notes.append(f"Note: {booking.notes}")
    lines = [
        "BEGIN:VEVENT",
        f"UID:{booking.id}@jarvis",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{_utc(start)}",
        f"DTEND:{_utc(start + timedelta(minutes=EVENT_MINUTES))}",
        f"SUMMARY:{_escape(title)}",
        f"DESCRIPTION:{_escape(' '.join(notes))}",
    ]
    if booking.address:
        lines.append(f"LOCATION:{_escape(booking.address)}")
    lines += [
        "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_escape(title)}", "TRIGGER:-PT1H", "END:VALARM",
        "END:VEVENT",
    ]
    return lines


async def render(user_id: str) -> str:
    since = (now().date() - timedelta(days=PAST_DAYS)).isoformat()
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(Booking)
            .where(Booking.user_id == user_id, Booking.status == "confirmed", Booking.date >= since)
            .order_by(Booking.date)
        )).scalars().all()
    stamp = _utc(datetime.now(timezone.utc))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//{settings.APP_NAME}//Bookings//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(settings.APP_NAME)} bookings",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]
    for booking in rows:
        lines += _event(booking, stamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
