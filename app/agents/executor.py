"""Runs a plan step by step, passing what each step learns to the next."""
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from app.tools.calendar_tool import add_to_calendar, check_calendar
from app.tools.calling import call_business
from app.tools.search_tool import search_places

logger = logging.getLogger(__name__)

TOOLS: dict[str, Callable[[dict], Awaitable[dict]]] = {
    "search_places":   search_places,
    "check_calendar":  check_calendar,
    "call_business":   call_business,
    "add_to_calendar": add_to_calendar,
}

# Names older prompts produced.
ALIASES = {"search_salons": "search_places", "call_salon": "call_business"}

StepCallback = Callable[[dict], Awaitable[None]]


def _step_status(output: dict) -> str:
    status = output.get("status")
    if status in ("error", "failed"):
        return "failed"
    if status in ("skipped", "deferred"):
        return status
    return "completed"


def _gate(tool: str, facts: dict) -> dict | None:
    """Returns an output that replaces running `tool`, when earlier steps make it pointless."""
    if tool == "call_business" and facts.get("searched") and not facts.get("business_name"):
        return {"status": "skipped", "message": "No business was found to call"}
    if tool == "add_to_calendar" and "call_status" in facts:
        if facts["call_status"] == "calling":
            return {"status": "deferred",
                    "message": "Will be added to your calendar once the call confirms a time"}
        if facts["call_status"] != "booked":
            return {"status": "skipped", "message": "Nothing was booked, so nothing to add"}
    return None


def _learn(tool: str, output: dict, facts: dict) -> None:
    if tool == "search_places":
        facts["searched"] = True
        top = output.get("top_pick") or {}
        if top:
            facts.update(business_name=top.get("name"), phone_number=top.get("phone_number"),
                         address=top.get("address"))
    elif tool == "call_business":
        facts["call_status"] = output.get("status")
        if output.get("booked_time"):
            facts["booked_time"] = output["booked_time"]
        if output.get("simulated"):
            # Don't write a real calendar event for a pretend booking.
            facts["simulate"] = True


def _summarize(results: list[dict]) -> str:
    parts = []
    for r in results:
        out, tool = r.get("output") or {}, r["tool"]
        if r["status"] == "failed":
            parts.append(f"{tool} failed: {out.get('message') or 'error'}")
        elif tool == "search_places" and out.get("top_pick"):
            parts.append(f"Found {out['top_pick']['name']}")
        elif tool == "check_calendar":
            parts.append("You're free" if out.get("available") else "You have a conflict")
        elif tool == "call_business":
            parts.append({
                "booked": f"Booked with {out.get('business')}",
                "calling": f"Calling {out.get('business')}",
            }.get(out.get("status"), out.get("message") or "Call skipped"))
        elif tool == "add_to_calendar":
            parts.append("Added to calendar" if r["status"] == "completed" else out.get("message", ""))
    return " → ".join(p for p in parts if p)


async def execute_plan(
    plan: dict,
    user_id: str | None,
    task_id: str | None = None,
    on_step: StepCallback | None = None,
) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    results: list[dict] = []

    for position, step in enumerate(plan.get("steps", [])):
        tool_name = ALIASES.get(step["tool"], step["tool"])
        tool = TOOLS.get(tool_name)
        logger.info("Step %d: %s", position + 1, tool_name)

        if tool is None:
            output = {"status": "error", "message": f"Unknown tool '{step['tool']}'"}
        elif (gated := _gate(tool_name, facts)) is not None:
            output = gated
        else:
            # Facts learned from earlier steps beat the planner's guesses.
            params = {**step.get("params", {}), **{k: v for k, v in facts.items() if v is not None},
                      "user_id": user_id, "task_id": task_id}
            try:
                output = await tool(params)
            except Exception as exc:
                logger.exception("Tool %s failed", tool_name)
                output = {"status": "error", "message": str(exc)}
            _learn(tool_name, output, facts)

        result = {
            "position": position,
            "tool": tool_name,
            "reason": step.get("reason", ""),
            "status": _step_status(output),
            "output": output,
        }
        results.append(result)
        if on_step:
            await on_step(result)

    statuses = [r["status"] for r in results]
    if not results or "completed" not in statuses:
        overall = "failed"
    elif "failed" in statuses or "skipped" in statuses:
        overall = "partial"
    else:
        overall = "completed"

    return {"goal": plan.get("goal"), "status": overall, "results": results, "summary": _summarize(results)}
