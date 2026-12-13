"""Bookings Jarvis has made: listing, matching, updating, repeating them, and the regulars they reveal."""
import logging
import uuid
from datetime import date, timedelta

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import Booking, Task, TaskStatus
from app.tools.timeparse import now, parse_date

logger = logging.getLogger(__name__)

# Repeat bookings are set up this many days before the next one is due.
REPEAT_LEAD_DAYS = 7


async def list_bookings(user_id: str, include_past: bool = False) -> list[Booking]:
    async with AsyncSessionLocal() as db:
        query = select(Booking).where(Booking.user_id == user_id)
        if not include_past:
            query = query.where(Booking.status == "confirmed", Booking.date >= now().date().isoformat())
        result = await db.execute(query.order_by(Booking.date, Booking.created_at))
        return list(result.scalars().all())


async def get_booking(user_id: str, booking_id: str) -> Booking | None:
    try:
        key = uuid.UUID(str(booking_id))
    except ValueError:
        return None
    async with AsyncSessionLocal() as db:
        booking = await db.get(Booking, key)
        return booking if booking and booking.user_id == user_id else None


async def find_booking(user_id: str, booking_id: str | None = None, query: str | None = None) -> Booking | None:
    """The booking a request refers to: by id, else the soonest upcoming one matching the words in `query`."""
    if booking_id:
        return await get_booking(user_id, booking_id)
    upcoming = await list_bookings(user_id)
    words = [w for w in (query or "").lower().split() if len(w) > 2]
    if words:
        def score(b: Booking) -> int:
            text = f"{b.service} {b.business_name} {b.kind}".lower()
            return sum(w in text for w in words)
        best = max(upcoming, key=score, default=None)
        return best if best and score(best) else None
    return upcoming[0] if len(upcoming) == 1 else None


# ── Regulars ─────────────────────────────────────────────────────────────────
# A regular is the business the user last booked for a service. It is derived
# from confirmed bookings, so there is nothing extra to keep in sync.

def _service_key(service: str | None) -> str:
    return " ".join((service or "").lower().split())


async def list_regulars(user_id: str) -> list[dict]:
    """The last business booked for each service, newest first."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Booking).where(Booking.user_id == user_id, Booking.status == "confirmed",
                                  Booking.is_regular.is_(True))
            .order_by(Booking.date.desc(), Booking.created_at.desc())
        )
        regulars: dict[str, dict] = {}
        for b in result.scalars().all():
            key = _service_key(b.service)
            if key in regulars:
                regulars[key]["visits"] += b.business_name == regulars[key]["business_name"]
                continue
            regulars[key] = {
                "service": key, "kind": b.kind, "business_name": b.business_name,
                "phone_number": b.business_phone, "address": b.address,
                "time": b.time, "party_size": b.party_size, "last_date": b.date, "visits": 1,
            }
        return list(regulars.values())


async def find_regular(user_id: str | None, service: str | None) -> dict | None:
    """The regular for `service`: an exact match, else the one sharing the most words with it."""
    key = _service_key(service)
    if not user_id or not key:
        return None
    regulars = await list_regulars(user_id)
    exact = next((r for r in regulars if r["service"] == key), None)
    if exact:
        return exact
    words = {w for w in key.split() if len(w) > 2}
    def overlap(r: dict) -> int:
        return len(words & set(r["service"].split()))
    best = max(regulars, key=overlap, default=None)
    return best if best and overlap(best) else None


async def forget_regular(user_id: str, service: str) -> bool:
    """Stop treating past bookings for `service` as a regular. The bookings themselves stay."""
    key = _service_key(service)
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Booking).where(Booking.user_id == user_id, Booking.is_regular.is_(True)))
        matched = [b for b in result.scalars().all() if _service_key(b.service) == key]
        for b in matched:
            b.is_regular = False
        await db.commit()
        return bool(matched)


async def set_notes(user_id: str, booking_id: str, notes: str) -> Booking | None:
    booking = await get_booking(user_id, booking_id)
    if booking is None:
        return None
    async with AsyncSessionLocal() as db:
        row = await db.get(Booking, booking.id)
        row.notes = notes.strip() or None
        await db.commit()
    return await get_booking(user_id, booking_id)


async def stop_repeating(user_id: str, booking_id: str) -> Booking | None:
    """End a repeating series: the booking and the rest of its series stop scheduling new ones."""
    booking = await get_booking(user_id, booking_id)
    if booking is None:
        return None
    async with AsyncSessionLocal() as db:
        same = Booking.series_id == booking.series_id if booking.series_id else Booking.id == booking.id
        query = select(Booking).where(Booking.user_id == user_id, same)
        for b in (await db.execute(query)).scalars().all():
            b.repeat_every_weeks = None
        await db.commit()
    return await get_booking(user_id, booking_id)


async def start_repeating(user_id: str, booking_id: str, weeks: int) -> Booking | None:
    """Make a booking repeat every `weeks` weeks; Jarvis asks before booking each next one."""
    booking = await get_booking(user_id, booking_id)
    if booking is None or booking.status != "confirmed":
        return None
    async with AsyncSessionLocal() as db:
        row = await db.get(Booking, booking.id)
        if row.repeat_every_weeks is None:
            # Starting a series: the next one hasn't been prepared yet. (Changing the
            # interval of a running series keeps it, so nothing gets prepared twice.)
            row.next_scheduled = False
        row.repeat_every_weeks = weeks
        row.series_id = row.series_id or str(uuid.uuid4())
        await db.commit()
    return await get_booking(user_id, booking_id)


def _iso(value: str | None) -> str:
    try:
        return parse_date(value).isoformat()
    except ValueError:
        return value or now().date().isoformat()


async def record_booking(call: dict, calendar_event_id: str | None) -> Booking | None:
    if not call.get("user_id"):
        return None
    async with AsyncSessionLocal() as db:
        booking = Booking(
            user_id=call["user_id"],
            task_id=call.get("task_id"),
            series_id=call.get("series_id") or (str(uuid.uuid4()) if call.get("repeat_every_weeks") else None),
            kind=call.get("kind") or "appointment",
            business_name=call.get("business_name") or "Business",
            business_phone=call.get("business_phone"),
            address=call.get("address"),
            service=call.get("service") or "appointment",
            party_size=call.get("party_size"),
            date=_iso(call.get("date")),
            time=call.get("booked_time") or call.get("time") or "",
            calendar_event_id=calendar_event_id,
            repeat_every_weeks=call.get("repeat_every_weeks"),
        )
        db.add(booking)
        await db.commit()
        await db.refresh(booking)
        return booking


async def update_booking(booking_id: str, **fields) -> None:
    async with AsyncSessionLocal() as db:
        booking = await db.get(Booking, uuid.UUID(str(booking_id)))
        if booking:
            for key, value in fields.items():
                setattr(booking, key, value)
            await db.commit()


async def schedule_repeats(today: date | None = None) -> list[str]:
    """Create approval-ready tasks for repeat bookings coming due. Returns the new task ids."""
    today = today or now().date()
    created = []
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Booking).where(
            Booking.status == "confirmed", Booking.repeat_every_weeks.is_not(None), Booking.next_scheduled.is_(False),
        ))
        for booking in result.scalars().all():
            next_date = date.fromisoformat(booking.date) + timedelta(weeks=booking.repeat_every_weeks)
            if today < next_date - timedelta(days=REPEAT_LEAD_DAYS):
                continue
            call = {
                "business_name": booking.business_name, "phone_number": booking.business_phone,
                "address": booking.address, "service": booking.service, "party_size": booking.party_size,
                "kind": booking.kind, "date": next_date.isoformat(), "time": booking.time,
                "repeat_every_weeks": booking.repeat_every_weeks, "series_id": booking.series_id,
            }
            task = Task(
                user_id=booking.user_id,
                user_request=f"Repeat booking: {booking.service} at {booking.business_name} on {next_date:%a %b %d}",
                status=TaskStatus.QUEUED.value,
                plan={"goal": f"Book your regular {booking.service}", "steps": [
                    {"tool": "check_calendar", "reason": "Make sure you're free",
                     "params": {"date": next_date.isoformat(), "time_range": booking.time}},
                    {"tool": "call_business", "reason": f"Book your regular {booking.service}", "params": call},
                    {"tool": "add_to_calendar", "reason": "Save it", "params": {}},
                ]},
            )
            db.add(task)
            booking.next_scheduled = True
            await db.flush()
            created.append(str(task.id))
        await db.commit()
    if created:
        logger.info("Scheduled %d repeat booking(s)", len(created))
    return created
