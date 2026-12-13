"""Turns the loose date/time strings the planner and callers produce into datetimes."""
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

# Named parts of the day → (window start, window end, default booking hour)
DAY_PARTS: dict[str, tuple[int, int, int]] = {
    "morning":   (8, 12, 10),
    "afternoon": (12, 17, 14),
    "evening":   (17, 21, 18),
    "night":     (19, 23, 20),
}

# The lookbehind stops "HH:00" or "7:30" being read as hour 0 or hour 30.
_TIME_RE = re.compile(r"(?<![\d:])\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?=\W|$)", re.IGNORECASE)
_EXPLICIT_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)(?=\W|$)", re.IGNORECASE)


def tz() -> ZoneInfo:
    return ZoneInfo(settings.TIMEZONE)


def now() -> datetime:
    return datetime.now(tz())


def parse_date(value: str | None, today: date | None = None) -> date:
    """Understands ISO dates, today/tomorrow, weekday names and "next <weekday>".

    Raises ValueError for anything else so callers can report it.
    """
    today = today or now().date()
    text = (value or "tomorrow").strip().lower()

    if text in ("today", "tonight"):
        return today
    if text == "tomorrow":
        return today + timedelta(days=1)
    if text in ("day after tomorrow", "the day after tomorrow"):
        return today + timedelta(days=2)

    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass

    words = text.replace("this ", "").split()
    if words and words[-1] in WEEKDAYS:
        delta = (WEEKDAYS.index(words[-1]) - today.weekday()) % 7
        if delta == 0 or words[0] == "next":
            delta = delta or 7
        return today + timedelta(days=delta)

    cleaned = text.replace(",", "")
    for fmt in ("%B %d %Y", "%b %d %Y", "%B %d", "%b %d", "%d %B", "%d %b"):
        try:
            parsed = datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
        if "%Y" in fmt:
            return parsed
        candidate = parsed.replace(year=today.year)
        return candidate if candidate >= today else candidate.replace(year=today.year + 1)

    raise ValueError(f"Could not understand the date '{value}'")


def parse_time(value: str | None, default: time = time(14, 0)) -> time:
    """'14:30', '2pm', '2:30 PM', 'afternoon' → time. Falls back to `default`."""
    text = (value or "").strip().lower()
    if not text:
        return default
    if text in DAY_PARTS:
        return time(DAY_PARTS[text][2])
    if text in ("noon", "midday"):
        return time(12)

    match = _TIME_RE.search(text)
    if not match:
        return default
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    meridiem = (match.group(3) or "").replace(".", "").lower()
    if meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    elif not meridiem and not match.group(2) and 1 <= hour <= 7:
        # "at 3" for an appointment almost always means 3pm.
        hour += 12
    if hour > 23 or minute > 59:
        return default
    return time(hour, minute)


def time_window(value: str | None) -> tuple[time, time]:
    """The window of the day to check for availability."""
    text = (value or "").strip().lower()
    if text in DAY_PARTS:
        start, end, _ = DAY_PARTS[text]
        return time(start), time(end)
    if text and _TIME_RE.search(text):
        start = parse_time(text)
        return start, time(min(start.hour + 1, 23), start.minute)
    return time(8), time(21)


def find_offered_time(text: str) -> str | None:
    """First explicit clock time in a sentence, e.g. 'we have 2pm or 3pm' → '2pm'."""
    match = _EXPLICIT_TIME_RE.search(text or "")
    if not match:
        return None
    minutes = f":{match.group(2)}" if match.group(2) and match.group(2) != "00" else ""
    return f"{match.group(1)}{minutes}{match.group(3).replace('.', '').lower()}"


def friendly_time(value: str | None) -> str:
    """'19:00' → '7pm', '14:30' → '2:30pm'. Parts of day and other wording pass through."""
    text = (value or "").strip()
    if not re.fullmatch(r"\d{1,2}:\d{2}", text):
        return text
    at = parse_time(text)
    hour = at.hour % 12 or 12
    return f"{hour}{f':{at.minute:02d}' if at.minute else ''}{'am' if at.hour < 12 else 'pm'}"
