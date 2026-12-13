"""Runs a plan step by step, passing what each step learns to the next.

Before any real phone call the run pauses with status "awaiting_approval";
the task runner resumes it from that step once the user approves.
"""
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import settings
from app.tools.calendar_tool import add_to_calendar, check_calendar
from app.tools.calling import (
    CALL_TOOLS, ask_business, call_business, cancel_booking, get_quotes, preview, reschedule_booking,
)
from app.tools.search_tool import search_places

logger = logging.getLogger(__name__)

TOOLS: dict[str, Callable[[dict], Awaitable[dict]]] = {
    "search_places":      search_places,
    "check_calendar":     check_calendar,
    "call_business":      call_business,
    "ask_business":       ask_business,
    "get_quotes":         get_quotes,
    "reschedule_booking": reschedule_booking,
    "cancel_booking":     cancel_booking,
    "add_to_calendar":    add_to_calendar,
}

# Names older prompts produced.
ALIASES = {"search_salons": "search_places", "call_salon": "call_business"}

StepCallback = Callable[[dict], Awaitable[None]]


def step_status(output: dict) -> str:
    status = output.get("status")
    if status in ("error", "failed"):
        return "failed"
    if status in ("skipped", "deferred", "awaiting_approval"):
        return status
    return "completed"


def overall_status(statuses: list[str]) -> str:
    if "awaiting_approval" in statuses:
        return "awaiting_approval"
    if not statuses or "completed" not in statuses:
        return "failed"
    if "failed" in statuses or "skipped" in statuses:
        return "partial"
    return "completed"


def _needs_approval(tool: str) -> bool:
    return tool in CALL_TOOLS and settings.twilio_configured and settings.REQUIRE_CALL_APPROVAL


def _gate(tool: str, facts: dict) -> dict | None:
    """Returns an output that replaces running `tool`, when earlier steps make it pointless."""
    if tool in ("call_business", "ask_business", "get_quotes") and facts.get("searched") and not facts.get("business_name"):
        return {"status": "skipped", "message": "No business was found to call"}
    if tool == "add_to_calendar" and "call_status" in facts:
        if facts["call_status"] == "calling":
            return {"status": "deferred", "message": "Will be added to your calendar once the call confirms a time"}
        if facts["call_status"] != "booked":
            return {"status": "skipped", "message": "Nothing was booked, so nothing to add"}
    return None


def _learn(tool: str, output: dict, facts: dict) -> None:
    if tool == "search_places":
        facts["searched"] = True
        results = output.get("results") or []
        if results:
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
        if status == "failed":
            parts.append(out.get("message") or f"{tool} failed")
        elif tool == "search_places" and out.get("top_pick"):
            parts.append(f"Found {out['top_pick']['name']}")
        elif tool == "check_calendar":
            parts.append("You're free" if out.get("available") else "You have a conflict")
        elif tool == "ask_business" and out.get("answer"):
            parts.append(f"{out.get('business')}: “{out['answer']}”")
        elif tool in ("call_business", "reschedule_booking", "cancel_booking", "ask_business", "get_quotes"):
            parts.append(out.get("message") or "")
        elif tool == "add_to_calendar":
            parts.append("Added to calendar" if status == "completed" else out.get("message", ""))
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
    results: list[dict] = []
    paused_at = None

    for position, step in enumerate(plan.get("steps", [])):
        if position < start_at:
            continue
        tool_name = ALIASES.get(step["tool"], step["tool"])
        tool = TOOLS.get(tool_name)
        logger.info("Step %d: %s", position + 1, tool_name)

        # Facts learned from earlier steps beat the planner's guesses.
        params = {**step.get("params", {}), **{k: v for k, v in facts.items() if v is not None},
                  "user_id": user_id, "task_id": task_id, "step_position": position}

        if tool is None:
            output = {"status": "error", "message": f"Unknown tool '{step['tool']}'"}
        elif (gated := _gate(tool_name, facts)) is not None:
            output = gated
        elif _needs_approval(tool_name) and not (approved and position == start_at):
            output = await preview(tool_name, params)
            _learn(tool_name, output, facts)
        else:
            try:
                output = await tool(params)
            except Exception as exc:
                logger.exception("Tool %s failed", tool_name)
                output = {"status": "error", "message": str(exc)}
            _learn(tool_name, output, facts)

        result = {"position": position, "tool": tool_name, "reason": step.get("reason", ""),
                  "status": step_status(output), "output": output}
        results.append(result)
        if on_step:
            await on_step(result)
        if result["status"] == "awaiting_approval":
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
