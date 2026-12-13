from datetime import timedelta

from app.database import AsyncSessionLocal
from app.models import Booking
from app.services import calendar_feed
from app.tools.timeparse import now
from tests.conftest import make_user


def _day(offset: int) -> str:
    return (now().date() + timedelta(days=offset)).isoformat()


async def _book(user_id: str, **fields):
    async with AsyncSessionLocal() as db:
        db.add(Booking(user_id=user_id, **{"business_name": "Fade Bros", "service": "haircut",
                                            "date": _day(2), "time": "3pm", **fields}))
        await db.commit()


async def _feed(client, headers) -> str:
    res = await client.get("/bookings/calendar-feed", headers=headers)
    assert res.status_code == 200
    return res.json()["url"]


async def test_feed_lists_confirmed_bookings(client):
    user, headers = await make_user(client)
    await _book(user["id"], address="12 Queen St W, Toronto", business_phone="+14165550100")
    await _book(user["id"], kind="reservation", business_name="Trattoria", service="dinner", party_size=4,
                date=_day(5), time="7pm")
    await _book(user["id"], business_name="Cancelled Place", status="cancelled")
    await _book(user["id"], business_name="Long Ago", date=_day(-60))

    url = await _feed(client, headers)
    assert url.startswith("https://jarvis.example.test/calendar/") and url.endswith(".ics")
    # Same link every time until it's reset.
    assert await _feed(client, headers) == url

    res = await client.get(url.replace("https://jarvis.example.test", ""))
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/calendar")
    body = res.text
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert body.count("BEGIN:VEVENT") == 2
    assert "SUMMARY:Haircut at Fade Bros" in body
    assert "SUMMARY:Table for 4 at Trattoria" in body
    assert "LOCATION:12 Queen St W\\, Toronto" in body
    assert "Cancelled Place" not in body and "Long Ago" not in body
    # 3pm Toronto is 20:00 UTC in winter or 19:00 in summer.
    assert "T200000Z" in body or "T190000Z" in body
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))


async def test_feed_is_private_to_each_user(client):
    ada, ada_headers = await make_user(client)
    _, grace_headers = await make_user(client, email="grace@example.com")
    await _book(ada["id"])
    grace_url = await _feed(client, grace_headers)
    assert grace_url != await _feed(client, ada_headers)
    body = (await client.get(grace_url.replace("https://jarvis.example.test", ""))).text
    assert "BEGIN:VEVENT" not in body


async def test_reset_breaks_the_old_link(client):
    _, headers = await make_user(client)
    old = await _feed(client, headers)
    new = (await client.post("/bookings/calendar-feed/reset", headers=headers)).json()["url"]
    assert new != old
    assert (await client.get(old.replace("https://jarvis.example.test", ""))).status_code == 404
    assert (await client.get(new.replace("https://jarvis.example.test", ""))).status_code == 200
    assert (await client.get("/calendar/not-a-real-token.ics")).status_code == 404


async def test_feed_needs_sign_in_to_get_the_link(client):
    assert (await client.get("/bookings/calendar-feed")).status_code == 401


def test_long_lines_are_folded_without_splitting_characters():
    line = "SUMMARY:" + "Café crème " * 20
    folded = calendar_feed._fold(line)
    assert all(len(part.encode()) <= 75 for part in folded.split("\r\n"))
    assert folded.replace("\r\n ", "") == line


async def test_booking_notes_show_in_upcoming_and_the_feed(client):
    user, headers = await make_user(client)
    await _book(user["id"])
    booking = (await client.get("/bookings", headers=headers)).json()[0]
    assert booking["notes"] is None

    res = await client.put(f"/bookings/{booking['booking_id']}/notes", json={"notes": "  Bring my insurance card  "},
                           headers=headers)
    assert res.status_code == 200 and res.json()["notes"] == "Bring my insurance card"
    assert (await client.get("/bookings", headers=headers)).json()[0]["notes"] == "Bring my insurance card"

    url = await _feed(client, headers)
    body = (await client.get(url.replace("https://jarvis.example.test", ""))).text.replace("\r\n ", "")
    assert "Note: Bring my insurance card" in body

    # Empty clears it.
    res = await client.put(f"/bookings/{booking['booking_id']}/notes", json={"notes": ""}, headers=headers)
    assert res.json()["notes"] is None


async def test_notes_are_your_own_and_short(client):
    ada, ada_headers = await make_user(client)
    _, grace = await make_user(client, email="grace@example.com")
    await _book(ada["id"])
    booking_id = (await client.get("/bookings", headers=ada_headers)).json()[0]["booking_id"]
    assert (await client.put(f"/bookings/{booking_id}/notes", json={"notes": "hi"}, headers=grace)).status_code == 404
    assert (await client.put(f"/bookings/{booking_id}/notes", json={"notes": "x" * 501},
                             headers=ada_headers)).status_code == 422


async def test_feed_requests_are_rate_limited(client, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "CALENDAR_FEED_RATE_LIMIT", 3)
    _, headers = await make_user(client)
    path = (await _feed(client, headers)).replace("https://jarvis.example.test", "")
    for _ in range(3):
        assert (await client.get(path)).status_code == 200
    blocked = await client.get(path)
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
    # Guessing tokens counts too.
    assert (await client.get("/calendar/guess.ics")).status_code == 429
