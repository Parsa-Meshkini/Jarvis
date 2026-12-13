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
