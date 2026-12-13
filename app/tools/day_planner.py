"""plan_day, turn a list of errands into a timed itinerary.

"Saturday: haircut in the morning, then lunch nearby, then pick up dry
cleaning before 5" arrives from the planner as stops with a time window each.
This tool finds a place for every stop, reads the calendar for that day, gets
travel times between the places, and picks the order that keeps every stop in
its window with the least travel. Booking happens in later call_business
steps, one per stop, which the executor points at that stop's slot.
"""
import itertools
import logging
import re
from datetime import date, datetime, time, timedelta

from app.agents.memory import build_user_context
from app.tools.calendar_tool import check_calendar
from app.tools.search_tool import search_places
from app.tools.timeparse import DAY_PARTS, parse_date, parse_time, tz
from app.tools.travel import travel_matrix, travel_mode

logger = logging.getLogger(__name__)

MAX_STOPS = 5
# Travel a different order has to save, per stop moved, before it beats the order the user gave.
REORDER_MINUTES = 10
DAY_START, DAY_END = time(9), time(21)
# Meals people say instead of a time.
MEALS = {"breakfast": (8, 0, 10, 30), "brunch": (10, 0, 13, 0), "lunch": (11, 30, 14, 0), "dinner": (17, 30, 21, 0)}
_RANGE_RE = re.compile(r"^(.+?)\s*(?:-|–|to|until)\s*(.+)$")


def _clock(text: str) -> time | None:
    """A clock time, or None when the text isn't one (parse_time falls back to 2pm otherwise)."""
    text = text.strip().lower()
    if text in ("noon", "midday"):
        return time(12)
    if not re.search(r"\d", text):
        return None
    sentinel = time(0, 0, 1)
    at = parse_time(text, default=sentinel)
    return None if at == sentinel else at


def stop_window(when: str | None, day_start: time = DAY_START, day_end: time = DAY_END) -> tuple[time, time, bool]:
    """(earliest start, latest end, exact) for phrases like "morning", "before 17:00" or "12:00-13:30".

    `exact` means the stop should start at `earliest` (a single clock time).
    """
    text = (when or "").strip().lower()
    for word in ("in the ", "at ", "around ", "about "):
        text = text.removeprefix(word)
    if not text or text in ("any time", "anytime", "whenever", "flexible"):
        return day_start, day_end, False
    if text in DAY_PARTS:
        start, end, _ = DAY_PARTS[text]
        return time(start), time(end), False
    if text in MEALS:
        h1, m1, h2, m2 = MEALS[text]
        return time(h1, m1), time(h2, m2), False
    for word, is_end in (("before ", True), ("by ", True), ("until ", True), ("after ", False), ("from ", False)):
        if text.startswith(word) and (at := _clock(text[len(word):])):
            return (day_start, at, False) if is_end else (at, day_end, False)
    if (match := _RANGE_RE.match(text)) and (a := _clock(match.group(1))) and (b := _clock(match.group(2))):
        if b <= a and b.hour < 12:  # "11-1" means 11am to 1pm
            b = time(b.hour + 12, b.minute)
        return a, b, False
    if at := _clock(text):
        return at, day_end, True
    return day_start, day_end, False


def _minutes(value, default: int) -> int:
    try:
        return max(5, min(int(value), 8 * 60))
    except (TypeError, ValueError):
        return default


def _normalise_stops(raw_stops) -> list[dict]:
    stops, seen = [], set()
    for i, raw in enumerate(raw_stops if isinstance(raw_stops, list) else []):
        if isinstance(raw, str):
            raw = {"query": raw}
        if not isinstance(raw, dict):
            continue
        query = str(raw.get("query") or raw.get("service") or raw.get("label") or "").strip()
        if not query:
            continue
        label = str(raw.get("label") or query).strip()
        key = label.lower()
        if key in seen:
            label, key = f"{label} {i + 1}", f"{key} {i + 1}"
        seen.add(key)
        book = raw.get("book") in (True, "true", "yes", 1)
        stops.append({
            "stop": label, "key": key, "order": len(stops), "query": query,
            "when": str(raw.get("when") or raw.get("time") or "").strip(),
            "duration_minutes": _minutes(raw.get("duration_minutes"), 45 if book else 15),
            "book": book,
            "service": raw.get("service") or (query if book else None),
            "party_size": raw.get("party_size"),
            "notes": raw.get("notes"),
            "near": str(raw.get("near") or "").strip().lower() or None,
        })
    return stops[:MAX_STOPS]


async def _find_places(stops: list[dict], location: str, user_id) -> bool:
    """Search for every stop, stops "near" another one after it. Returns whether results were samples."""
    simulated = False
    by_key = {s["key"]: s for s in stops}
    anchor_of = lambda s: by_key.get(s["near"]) if by_key.get(s["near"]) is not s else None  # noqa: E731
    pending = list(stops)
    while pending:
        # Anchors are searched first; a cycle of "near"s just goes in order.
        stop = next((s for s in pending if anchor_of(s) is None or "name" in anchor_of(s)), pending[0])
        pending.remove(stop)
        where = (anchor_of(stop) or {}).get("address") or location
        found = await search_places({"query": stop["query"], "location": where, "user_id": user_id})
        simulated = simulated or bool(found.get("simulated"))
        results = found.get("results") or []
        top = results[0] if results else {}
        stop.update(
            name=top.get("name"), address=top.get("address"), phone_number=top.get("phone_number"),
            location=top.get("location"), maps_url=top.get("maps_url"),
            alternatives=[{"name": r.get("name"), "phone_number": r.get("phone_number"), "address": r.get("address")}
                          for r in results[1:] if r.get("phone_number")],
        )
    return simulated


async def _busy(day: date, user_id) -> tuple[list[tuple[datetime, datetime, str]], dict]:
    checked = await check_calendar({"date": day.isoformat(), "user_id": user_id})
    slots = []
    for slot in checked.get("busy_slots") or []:
        try:
            slots.append((datetime.fromisoformat(slot["start"]), datetime.fromisoformat(slot["end"]),
                          slot.get("title") or "Busy"))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(slots), checked


def _schedule(order: tuple[int, ...], stops: list[dict], travel, busy, day: date, day_start: time) -> dict:
    """Times for visiting stops in `order`, starting each as early as its window and the calendar allow."""
    at = lambda t: datetime.combine(day, t, tzinfo=tz())  # noqa: E731
    legs, clock, prev = [], at(day_start), None
    late_stops = late_minutes = total_travel = 0
    for idx in order:
        stop = stops[idx]
        trip = travel[prev][idx] if prev is not None else None
        arrive = clock + timedelta(minutes=trip["minutes"]) if trip else clock
        start = max(arrive, at(stop["earliest"]))
        duration = timedelta(minutes=stop["duration_minutes"])
        moved_for = None
        for b_start, b_end, title in busy:  # sorted, so one pass pushes past back-to-back events
            if start < b_end and start + duration > b_start:
                start, moved_for = b_end, title
        end = start + duration
        latest = at(stop["latest"])
        late = max(0, int((end - latest).total_seconds() // 60))
        if stop["exact"] and start > at(stop["earliest"]):
            late = max(late, int((start - at(stop["earliest"])).total_seconds() // 60))
        late_stops += late > 0
        late_minutes += late
        total_travel += trip["minutes"] if trip else 0
        legs.append({"idx": idx, "start": start, "end": end, "trip": trip, "late": late, "moved_for": moved_for})
        clock, prev = end, idx
    _close_gaps(legs, stops, busy, at)
    # Keep the order the user said things in unless another saves real travel time.
    shuffled = sum(1 for a, b in itertools.combinations(order, 2) if a > b)
    return {"legs": legs, "score": (late_stops, late_minutes, total_travel + REORDER_MINUTES * shuffled, clock)}


def _close_gaps(legs: list[dict], stops: list[dict], busy, at) -> None:
    """Start stops later when that just means waiting around before the next one.

    A morning haircut followed by lunch at 11:30 should be at 10:30, not 9:00.
    """
    for i in range(len(legs) - 2, -1, -1):
        leg, nxt = legs[i], legs[i + 1]
        stop = stops[leg["idx"]]
        if leg["late"] or stop["exact"]:
            continue
        duration = leg["end"] - leg["start"]
        leave_by = nxt["start"] - timedelta(minutes=nxt["trip"]["minutes"] if nxt["trip"] else 0)
        start = min(leave_by, at(stop["latest"])) - duration
        if start <= leg["start"] or any(start < b_end and start + duration > b_start for b_start, b_end, _ in busy):
            continue
        leg["start"], leg["end"] = start, start + duration


def _when_text(stop: dict) -> str:
    return stop["when"] or "any time"


async def plan_day(params: dict) -> dict:
    try:
        day = parse_date(params.get("date"))
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    stops = _normalise_stops(params.get("stops"))
    if not stops:
        return {"status": "error", "message": "No stops to plan, tell me what you'd like to get done"}

    user_id = params.get("user_id")
    location = (params.get("location") or "").strip() or (await build_user_context(user_id))["location"]
    mode = travel_mode(params.get("mode"))
    day_start = _clock(str(params.get("start") or "")) or DAY_START
    day_end = _clock(str(params.get("end") or "")) or DAY_END
    for stop in stops:
        stop["earliest"], stop["latest"], stop["exact"] = stop_window(stop["when"], day_start, day_end)

    simulated = await _find_places(stops, location, user_id)
    busy, calendar = await _busy(day, user_id)
    travel = await travel_matrix([{"address": s.get("address"), "location": s.get("location")} for s in stops], mode)

    best = min((_schedule(order, stops, travel, busy, day, day_start)
                for order in itertools.permutations(range(len(stops)))), key=lambda plan: plan["score"])

    itinerary = []
    for leg in best["legs"]:
        stop, trip = stops[leg["idx"]], leg["trip"]
        note = None
        if leg["late"]:
            note = f"Doesn't fit {_when_text(stop)}, about {leg['late']} min over"
        elif leg["moved_for"]:
            note = f"After '{leg['moved_for']}' on your calendar"
        if not stop.get("name"):
            note = f"No place found for '{stop['query']}'"
        itinerary.append({
            "stop": stop["stop"], "query": stop["query"], "when": stop["when"],
            "name": stop.get("name"), "address": stop.get("address"), "phone_number": stop.get("phone_number"),
            "maps_url": stop.get("maps_url"), "alternatives": stop.get("alternatives") or [],
            "date": day.isoformat(), "start": f"{leg['start']:%H:%M}", "end": f"{leg['end']:%H:%M}",
            "duration_minutes": stop["duration_minutes"], "book": stop["book"], "service": stop["service"],
            "party_size": stop["party_size"], "notes": stop["notes"],
            "travel_minutes": trip["minutes"] if trip else None,
            "travel_km": trip["km"] if trip else None,
            "travel_estimated": trip["estimated"] if trip else None,
            "fits": not leg["late"] and bool(stop.get("name")),
            "note": note,
        })

    estimated = any(leg["travel_estimated"] for leg in itinerary)
    first, last = itinerary[0], itinerary[-1]
    message = (f"Planned {len(itinerary)} stop{'s' if len(itinerary) != 1 else ''} on {day:%a %b} {day.day}, "
               f"{first['start']} to {last['end']}")
    if estimated:
        message += ", travel times are estimates"
    if misfits := [leg["stop"] for leg in itinerary if not leg["fits"]]:
        message += f". Doesn't fit: {', '.join(misfits)}"

    return {
        "status": "success",
        "simulated": simulated,
        "date": day.isoformat(),
        "location": location,
        "mode": mode,
        "itinerary": itinerary,
        "travel_estimated": estimated,
        "total_travel_minutes": sum(leg["travel_minutes"] or 0 for leg in itinerary),
        "calendar_simulated": bool(calendar.get("simulated")),
        "busy_slots": calendar.get("busy_slots") or [],
        "message": message,
    }
