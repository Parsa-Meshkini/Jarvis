"""call_business — phone a business with Twilio to book on the user's behalf.

The call itself is driven by the webhooks in app/api/voice.py; this only
starts it and records the context those webhooks need.
"""
import asyncio
import logging
import uuid

from app.agents.memory import build_user_context
from app.core.config import settings
from app.core.public_url import get_public_url
from app.database import AsyncSessionLocal
from app.models import User
from app.services import voice_calls

logger = logging.getLogger(__name__)


async def _client_name(user_id: str | None) -> str:
    context = await build_user_context(user_id)
    if context.get("name"):
        return context["name"]
    if user_id:
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, uuid.UUID(str(user_id)))
                if user:
                    return user.name.split()[0]
        except (ValueError, TypeError):
            pass
    return ""


def _destination(found_number: str | None) -> tuple[str | None, str]:
    """Which number to dial, and why."""
    if settings.TEST_BUSINESS_PHONE:
        return settings.TEST_BUSINESS_PHONE, "test number (TEST_BUSINESS_PHONE)"
    if found_number and settings.ALLOW_REAL_BUSINESS_CALLS:
        return found_number, "business number"
    if found_number:
        return None, "Calling real businesses is turned off — set ALLOW_REAL_BUSINESS_CALLS=true or TEST_BUSINESS_PHONE"
    return None, "No phone number was found for this business"


async def call_business(params: dict) -> dict:
    business = params.get("business_name") or params.get("name") or "the business"
    service = params.get("service") or "appointment"
    date = params.get("date") or "tomorrow"
    time_pref = params.get("time") or params.get("time_preference") or "afternoon"
    user_id = params.get("user_id")

    if not settings.twilio_configured:
        return {
            "status": "booked", "simulated": True, "business": business,
            "booked_time": time_pref, "date": date,
            "message": f"Simulated call to {business} for a {service} on {date} ({time_pref}) — set Twilio keys for real calls",
        }

    to_number, reason = _destination(params.get("phone_number"))
    if not to_number:
        return {"status": "skipped", "business": business, "message": reason}

    public_url = await get_public_url()
    if not public_url:
        return {"status": "error", "business": business,
                "message": "No public URL for Twilio webhooks — set PUBLIC_URL or run ngrok"}

    call = await voice_calls.create_call(
        user_id=user_id,
        task_id=params.get("task_id"),
        direction="outbound",
        business_name=business,
        service=service,
        date=date,
        time=time_pref,
        client_name=await _client_name(user_id),
        to_number=to_number,
    )
    cid = call["call_id"]

    from twilio.rest import Client

    def dial():
        client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        return client.calls.create(
            to=to_number,
            from_=settings.TWILIO_PHONE_NUMBER,
            url=f"{public_url}/voice/outbound?cid={cid}",
            method="POST",
            status_callback=f"{public_url}/voice/status-callback?cid={cid}",
            status_callback_event=["initiated", "ringing", "answered", "completed"],
            status_callback_method="POST",
        )

    try:
        twilio_call = await asyncio.to_thread(dial)
    except Exception as exc:
        logger.error("Twilio call failed: %s", exc)
        await voice_calls.update_call(cid, status="failed")
        return {"status": "error", "business": business, "message": f"Could not place the call: {exc}"}

    await voice_calls.update_call(cid, call_sid=twilio_call.sid, status="calling")
    logger.info("Calling %s (%s) — call %s", business, reason, cid)
    return {
        "status": "calling",
        "call_id": cid,
        "business": business,
        "message": f"Calling {business} now — follow the live transcript in the Voice tab",
    }
