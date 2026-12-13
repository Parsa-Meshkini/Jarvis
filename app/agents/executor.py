"""Runs a plan step by step, passing what each step learns to the next.

Before any real phone call the run pauses with status "awaiting_approval";
the task runner resumes it from that step once the user approves.

When the user has a regular for the service being booked, that business is
called first and anything search_places finds becomes a fallback.

A day plan (plan_day) books several places. Its itinerary is kept as one set
of facts per stop ("legs"), and a step with a `stop` param sees that stop's
business and time slot instead of the shared facts.
"""
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import settings
from app.services.bookings import find_regular
from app.tools.calendar_tool import add_to_calendar, check_calendar
from app.tools.day_planner import plan_day
from app.tools.calling import (
    CALL_TOOLS, RESERVATION_WORDS, ask_business, call_business, cancel_booking, check_stock, get_quotes, hold_for_me,
    lower_my_bill, next_calling_time, outside_calling_hours, preview, reschedule_booking,
)
from app.tools.search_tool import search_places
from app.tools.timeparse import friendly_time, now

logger = logging.getLogger(__name__)

TOOLS: dict[str, Callable[[dict], Awaitable[dict]]] = {
    "search_places":      search_places,
    "check_calendar":     check_calendar,
    "call_business":      call_business,
    "ask_business":       ask_business,
    "get_quotes":         get_quotes,
    "check_stock":        check_stock,
    "reschedule_booking": reschedule_booking,
    "cancel_booking":     cancel_booking,
    "hold_for_me":        hold_for_me,
    "lower_my_bill":      lower_my_bill,
    "add_to_calendar":    add_to_calendar,
    "plan_day":           plan_day,
}

# Names older prompts produced.
ALIASES = {"search_salons": "search_places", "call_salon": "call_business"}

StepCallback = Callable[[dict], Awaitable[None]]


def step_status(output: dict) -> str:
    status = output.get("status")
    if status in ("error", "failed"):
        return "failed"
    if status in ("skipped", "deferred", "awaiting_approval", "scheduled"):
        return status
    return "completed"


def overall_status(statuses: list[str]) -> str:
    if "awaiting_approval" in statuses:
        return "awaiting_approval"
    if "scheduled" in statuses:
        return "scheduled"
    if not statuses or "completed" not in statuses:
        return "failed"
    if "failed" in statuses or "skipped" in statuses:
        return "partial"
    return "completed"


def _needs_approval(tool: str) -> bool:
    return tool in CALL_TOOLS and settings.twilio_configured and settings.REQUIRE_CALL_APPROVAL


async def _regular_for(plan: dict, user_id: str | None) -> dict | None:
    """The user's regular for the plan's booking, when Jarvis should call it first.

    Not when the plan already names a business (repeat bookings, booking from a quote), the user named one,
    or it is a restaurant table: those depend on the cuisine, so only "my usual" picks the last place.
    Nor for a day plan, where plan_day picks each stop's place.
    """
    step = next((s for s in plan.get("steps", []) if ALIASES.get(s["tool"], s["tool"]) == "call_business"), None)
    if step is None or (step.get("params") or {}).get("stop"):
        return None
    params = step.get("params") or {}
    use = params.get("use_regular")
    if use is False or params.get("business_name") or params.get("phone_number"):
        return None
    service = params.get("service") or ""
    if use is not True and (params.get("kind") == "reservation" or service.lower() in RESERVATION_WORDS):
        return None
    regular = await find_regular(user_id, service)
    if use is True:
        return regular or {"missing": service or "that"}
    # Without a number there's nothing to call first, so just search.
    return regular if regular and regular.get("phone_number") else None


def _digits(phone: str | None) -> str:
    return "".join(c for c in phone or "" if c.isdigit())[-10:]


def _same_place(place: dict, regular: dict) -> bool:
    if (place.get("name") or "").lower().strip() == regular["business_name"].lower().strip():
        return True
    return bool(_digits(place.get("phone_number"))) and _digits(place.get("phone_number")) == _digits(regular["phone_number"])


def _with_regular_time(tool: str, params: dict, regular: dict | None) -> dict:
    """"Same as last time" with no time given means the time they usually go."""
    if not regular or not regular.get("time"):
        return params
    if tool == "call_business" and not params.get("time") and not params.get("time_preference"):
        return {**params, "time": regular["time"]}
    if tool == "check_calendar" and not params.get("time_range") and not params.get("time"):
        return {**params, "time_range": regular["time"]}
    return params


def _gate(tool: str, facts: dict) -> dict | None:
    """Returns an output that replaces running `tool`, when earlier steps make it pointless."""
    if facts.get("fits") is False and tool in CALL_TOOLS:
        return {"status": "skipped", "message": "This stop doesn't fit the day, so Jarvis didn't call"}
    if facts.get("fits") is False and tool == "add_to_calendar":
        return {"status": "skipped", "message": "This stop doesn't fit the day, so nothing to add"}
    if tool == "call_business" and (facts.get("regular") or {}).get("missing") and not facts.get("business_name"):
        what = facts["regular"]["missing"]
        return {"status": "skipped",
                "message": f"I don't know your usual place for {what} yet, ask me to find one and I'll remember it"}
    calls_a_found_place = tool in ("call_business", "ask_business", "get_quotes", "check_stock", "hold_for_me",
                                   "lower_my_bill")
    if calls_a_found_place and facts.get("searched") and not facts.get("business_name"):
        return {"status": "skipped", "message": "No business was found to call"}
    if tool == "add_to_calendar" and "call_status" in facts:
        if facts["call_status"] == "calling":
            return {"status": "deferred", "message": "Will be added to your calendar once the call confirms a time"}
        if facts["call_status"] != "booked":
            return {"status": "skipped", "message": "Nothing was booked, so nothing to add"}
    return None


# The facts each itinerary stop hands to its call_business / add_to_calendar steps.
LEG_FACTS = ("business_name", "phone_number", "address", "alternatives", "date", "time", "service",
             "party_size", "notes", "duration_minutes", "fits")


def _stop_key(step: dict) -> str | None:
    stop = (step.get("params") or {}).get("stop")
    return str(stop).strip().lower() if stop not in (None, "") else None


def _leg(key: str, facts: dict) -> dict | None:
    legs = facts.get("legs") or {}
    if key in legs:
        return legs[key]
    # The planner sometimes words the label a little differently ("dry cleaning" / "dry cleaning pickup").
    close = [k for k in legs if key in k or k in key]
    return legs[close[0]] if len(close) == 1 else None


def _learn(tool: str, output: dict, facts: dict) -> None:
    if tool == "plan_day":
        facts["legs"] = {
            leg["stop"].lower(): {
                "searched": True,
                **{k: v for k, v in {**leg, "business_name": leg.get("name"), "time": leg.get("start")}.items()
                   if k in LEG_FACTS},
            }
            for leg in output.get("itinerary") or []
        }
    elif tool == "search_places":
        facts["searched"] = True
        results = output.get("results") or []
        regular = facts.get("regular")
        if regular and regular.get("business_name"):
            # Call the regular first, the places found are the backups.
            facts["alternatives"] = [
                {"name": r.get("name"), "phone_number": r.get("phone_number"), "address": r.get("address")}
                for r in results if r.get("phone_number") and not _same_place(r, regular)
            ]
        elif results:
            # Places Google says are closed right now go last; unknown counts as open.
            results = sorted(results, key=lambda r: r.get("open_now") is False)
            top = results[0]
            facts.update(business_name=top.get("name"), phone_number=top.get("phone_number"),
                         address=top.get("address"))
            # Backups if the first place can't help.
            facts["alternatives"] = [
                {"name": r.get("name"), "phone_number": r.get("phone_number"), "address": r.get("address")}
                for r in results[1:] if r.get("phone_number")
            ]
    elif tool == "call_business":
        facts["call_status"] = output.get("status")
        if output.get("booked_time"):
            facts["booked_time"] = output["booked_time"]
        if output.get("simulated"):
            # Don't write a real calendar event for a pretend booking.
            facts["simulate"] = True


def summarize(results: list[dict]) -> str:
    parts = []
    for r in results:
        out, tool, status = r.get("output") or {}, r["tool"], r["status"]
        if status in ("pending", "awaiting_approval"):
            continue
        if status == "scheduled":
            parts.append(out.get("message") or "")
            continue
        if status == "failed":
            parts.append(out.get("message") or f"{tool} failed")
        elif tool == "search_places" and out.get("top_pick"):
            parts.append(f"Found {out['top_pick']['name']}")
        elif tool == "check_calendar":
            parts.append("You're free" if out.get("available") else "You have a conflict")
        elif tool == "ask_business" and out.get("answer"):
            parts.append(f"{out.get('business')}: “{out['answer']}”")
        elif tool in ("call_business", "reschedule_booking", "cancel_booking", "ask_business", "get_quotes",
                      "check_stock", "hold_for_me", "lower_my_bill"):
            parts.append(out.get("message") or "")
        elif tool == "add_to_calendar":
            parts.append("Added to calendar" if status == "completed" else out.get("message", ""))
        elif tool == "plan_day":
            parts.append(out.get("message") or "")
    return " → ".join(p for p in parts if p)


async def execute_plan(
    plan: dict,
    user_id: str | None,
    task_id: str | None = None,
    on_step: StepCallback | None = None,
    start_at: int = 0,
    facts: dict | None = None,
    approved: bool = False,
) -> dict[str, Any]:
    """Run steps from `start_at`. `approved` lets the call at `start_at` go ahead without asking again."""
    facts = dict(facts or {})
    if start_at == 0 and "regular" not in facts:  # a resumed run keeps the business the user approved
        facts["regular"] = await _regular_for(plan, user_id)
        if facts["regular"] and facts["regular"].get("business_name"):
            facts.update(business_name=facts["regular"]["business_name"],
                         phone_number=facts["regular"]["phone_number"], address=facts["regular"]["address"])
    results: list[dict] = []
    paused_at = None

    for position, step in enumerate(plan.get("steps", [])):
        if position < start_at:
            continue
        tool_name = ALIASES.get(step["tool"], step["tool"])
        tool = TOOLS.get(tool_name)
        logger.info("Step %d: %s", position + 1, tool_name)

        # A step for one stop of a day plan reads from, and learns into, that stop's own facts.
        stop = _stop_key(step)
        leg = _leg(stop, facts) if stop else None
        scope = leg if leg is not None else facts
        known = {**facts, **leg} if leg is not None else facts

        # Facts learned from earlier steps beat the planner's guesses.
        params = {**_with_regular_time(tool_name, step.get("params", {}), facts.get("regular")),
                  **{k: v for k, v in known.items() if v is not None and k != "legs"},
                  "user_id": user_id, "task_id": task_id, "step_position": position}

        if tool is None:
            output = {"status": "error", "message": f"Unknown tool '{step['tool']}'"}
        elif stop and leg is None and "legs" in facts:
            output = {"status": "error", "message": f"There's no stop called '{step['params']['stop']}' in the day plan"}
        elif (gated := _gate(tool_name, known)) is not None:
            output = gated
            _learn(tool_name, output, scope)  # a skipped call means nothing to add to the calendar
        elif _needs_approval(tool_name) and not (approved and position == start_at):
            output = await preview(tool_name, params)
            _learn(tool_name, output, scope)
        elif tool_name in CALL_TOOLS and settings.twilio_configured and outside_calling_hours():
            # Too late or early to phone a business: wait for calling hours, then call.
            when = next_calling_time()
            output = {"status": "scheduled", "scheduled_for": when.isoformat(),
                      "message": f"Outside calling hours, Jarvis will call at {friendly_time(when.strftime('%H:%M'))} "
                                 f"{'today' if when.date() == now().date() else 'tomorrow'}"}
        else:
            try:
                output = await tool(params)
            except Exception as exc:
                logger.exception("Tool %s failed", tool_name)
                output = {"status": "error", "message": str(exc)}
            _learn(tool_name, output, scope)
        if leg is not None:
            # A call that ends later resolves this stop's calendar step, not another stop's.
            output = {**output, "stop": stop}

        result = {"position": position, "tool": tool_name, "reason": step.get("reason", ""),
                  "status": step_status(output), "output": output}
        results.append(result)
        if on_step:
            await on_step(result)
        if result["status"] in ("awaiting_approval", "scheduled"):
            paused_at = position
            break

    return {
        "goal": plan.get("goal"),
        "status": overall_status([r["status"] for r in results]),
        "results": results,
        "summary": summarize(results),
        "paused_at": paused_at,
        "facts": facts,
    }
