import json
import logging
from datetime import timedelta

from app.agents.executor import TOOLS
from app.agents.memory import build_user_context
from app.agents.prompts import PLANNER_PROMPT
from app.services.bookings import list_regulars
from app.services.llm_service import complete_json
from app.tools.timeparse import now

logger = logging.getLogger(__name__)

MAX_STEPS = 10  # a day plan: plan_day, then a call and a calendar step per booking


def _system_prompt() -> str:
    current = now()
    days = "\n".join(
        f"- {d:%A} {d:%b %d}: {d.isoformat()}" + (" (today)" if i == 0 else " (tomorrow)" if i == 1 else "")
        for i, d in ((i, current.date() + timedelta(days=i)) for i in range(14))
    )
    return PLANNER_PROMPT.format(
        today=current.date().isoformat(),
        weekday=current.strftime("%A"),
        time=current.strftime("%H:%M"),
        timezone=current.tzname(),
        days=days,
    )


def _normalise(plan: dict) -> dict:
    steps = []
    for raw in plan.get("steps") or []:
        if not isinstance(raw, dict) or not raw.get("tool"):
            continue
        params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
        steps.append({"tool": str(raw["tool"]), "reason": str(raw.get("reason") or ""), "params": params})
    return {"goal": str(plan.get("goal") or "Handle the request"), "steps": steps[:MAX_STEPS]}


async def plan_task(user_input: str, user_id: str | None) -> dict:
    """Ask the LLM for a plan, personalised with the user's saved preferences.

    Raises LLMError when the model is unavailable or returns unusable output.
    """
    context: dict = await build_user_context(user_id)
    if user_id:
        # The places they keep going back to, e.g. "haircut": "High Altitude Barbershop, usually 2pm".
        context["regulars"] = {r["service"]: f"{r['business_name']}, usually {r['time']}" if r["time"]
                               else r["business_name"] for r in await list_regulars(user_id)}
    prompt = (
        f"USER REQUEST: {user_input}\n\n"
        f"USER CONTEXT:\n{json.dumps({k: v for k, v in context.items() if v}, indent=2)}"
    )
    plan = _normalise(await complete_json(_system_prompt(), prompt))

    unknown = [s["tool"] for s in plan["steps"] if s["tool"] not in TOOLS]
    if unknown:
        logger.warning("Planner proposed unknown tools: %s", unknown)
    return plan
