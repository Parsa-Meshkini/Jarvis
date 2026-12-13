""""Lower my bill": once hold_flow has a person on the line, ask what they'll offer to keep the client.

The model writes each reply and notes any offer it hears. Code enforces the rules
that matter: Jarvis never accepts anything, and when the agent wants to verify the
account Jarvis never makes details up. It connects the client instead (the same
warm transfer as hold for me) or, without the client's number, ends politely.
"""
import json
import logging
import re

from app.agents.prompts import BILLS_PROMPT
from app.services.llm_service import LLMError, complete_json

logger = logging.getLogger(__name__)

# The agent wants to check who's calling: Jarvis can't answer these.
VERIFY_RE = re.compile(
    r"\b(account (number|holder|owner)|pin|passcode|password|security (question|code|answer|word)|"
    r"date of birth|birth ?date|last (four|4)|social insurance|sin number|postal code on|address on (the|your) account|"
    r"verify (the |your |their )?(account|identity|you|who)|verification|authori[sz]ed (user|person)|one.time code)\b",
    re.IGNORECASE)
# Jarvis saying yes to an offer, in any words.
ACCEPT_RE = re.compile(
    r"\b(i'?ll take it|we'?ll take it|they'?ll take it|take the offer|accept (it|that|the offer|this)|"
    r"(go ahead|please) (and )?(apply|add|sign|switch|lock|set)|sign (me|them|us) up|lock (it|that) in|"
    r"that'?s a deal|it'?s a deal|we have a deal|let'?s do (it|that))\b", re.IGNORECASE)
# The agent asking whether to go ahead with something.
APPLY_QUESTION_RE = re.compile(
    r"\b(apply|add (it|that|this)|switch (you|them)|sign (you|them) up|set (it|that) up|lock (it|that) in|"
    r"go ahead|would you like (it|that|to)|do you want (it|that|to)|shall i|should i)\b", re.IGNORECASE)
YES_RE = re.compile(r"^\W*(yes|yeah|yep|sure|okay|ok|sounds (good|great)|perfect|great|absolutely|please do)\b",
                    re.IGNORECASE)

WONT_ACCEPT = ("That sounds promising, but I can't accept anything on my client's behalf. "
               "I'll pass it along and they'll get back to you.")


def _clean(text) -> str:
    return " ".join(str(text or "").replace("*", "").replace("#", "").split())


def opening(call: dict, client: str) -> str:
    """What Jarvis says once a person picks up."""
    service = call.get("service") or "monthly"
    bill = f", which is {call['current_bill']} right now" if call.get("current_bill") else ""
    return (f"Hi, thanks for picking up! I'm Jarvis, an AI assistant calling for my client{', ' + client if client else ''}, "
            f"about their {service} bill{bill}. They'd like to bring it down. Are there any offers or discounts you "
            "could give them to stay?")


def offer_text(offer: dict) -> str:
    """{'price': '$55/month', 'term': '12 months'} → '$55/month for 12 months'."""
    text = offer["price"]
    if offer.get("term"):
        text += f" for {offer['term']}"
    if offer.get("conditions"):
        text += f" ({offer['conditions']})"
    return text


def _offer(raw) -> dict | None:
    if not isinstance(raw, dict) or not _clean(raw.get("price")):
        return None
    return {"price": _clean(raw["price"]), "term": _clean(raw.get("term")) or None,
            "conditions": _clean(raw.get("conditions")) or None}


async def negotiate(call: dict, heard: str) -> tuple[str, dict, str | None]:
    """Jarvis's next line to the agent. Same contract as call_flow.respond, plus a "transfer" final status."""
    from app.services.call_flow import _name, _sounds_like_goodbye

    offers = list(call.get("offers") or [])
    talk = (call.get("transcript") or [])[call.get("talk_from", 0):]
    payload = {
        "FACTS": {k: v for k, v in {
            "company": call.get("business_name"),
            "client_first_name": _name(call.get("client_name")) or None,
            "service": call.get("service"),
            "current_bill": call.get("current_bill"),
            "offers_so_far": [offer_text(o) for o in offers] or None,
        }.items() if v},
        "transcript": [{"speaker": "Jarvis" if t["role"] == "assistant" else "Agent", "said": t["content"]}
                       for t in talk[-14:]],
        "agent_just_said": heard,
    }
    patch: dict = {}
    try:
        out = await complete_json(BILLS_PROMPT, json.dumps(payload), max_tokens=200, temperature=0.4)
    except LLMError as exc:
        logger.error("Bill reply failed: %s", exc)
        return "Sorry, I didn't quite catch that, could you say it again?", patch, None

    if (offer := _offer(out.get("offer"))) and offer not in offers:
        offers.append(offer)
        patch["offers"] = offers

    if out.get("needs_verification") or VERIFY_RE.search(heard):
        if call.get("user_phone"):
            patch.update(status="transferring", verification=True)
            return ("I'm not able to verify the account myself, but I can bring my client, the account holder, on "
                    "the line right now. Please hold one moment while I connect them."), patch, "transfer"
        patch["verification"] = True
        return ("I'm not able to verify the account myself, so I'll have my client call back. "
                "Thanks so much for your help, goodbye!"), patch, "verification"

    reply = _clean(out.get("reply")) or "Sorry, could you say that again?"
    if ACCEPT_RE.search(reply) or (APPLY_QUESTION_RE.search(heard) and YES_RE.search(reply)):
        reply = WONT_ACCEPT

    if out.get("outcome") == "done" or _sounds_like_goodbye(heard):
        ending = reply if _sounds_like_goodbye(reply) else "Thanks so much for your help, goodbye!"
        return ending, patch, "offered" if offers else "no-offer"
    return reply, patch, None


async def finish(call: dict, final_status: str) -> dict | None:
    """The outcome of a bill call, or None when hold_flow's own wording fits (nobody picked up)."""
    business = call.get("business_name") or "They"
    offers = call.get("offers") or []
    best = " Best so far: " + offer_text(offers[0]) + "." if offers else ""
    if call.get("transferred"):
        return {"status": "connected", "offers": offers,
                "message": f"{business} needed to verify the account, so I connected you.{best}"}
    if offers:
        listed = "; or ".join(offer_text(o) for o in offers)
        return {"status": "offered", "offers": offers,
                "message": f"{business} will drop it to {listed}. Nothing was accepted, call them back to take one"}
    if final_status == "missed":
        return None
    if call.get("verification"):
        return {"status": "no_offer", "offers": [],
                "message": f"{business} wanted to verify the account holder before talking offers, so I ended the "
                           "call politely. Save your phone number in Memory and I can connect you next time"}
    if call.get("human_at"):
        return {"status": "no_offer", "offers": [],
                "message": f"{business} didn't have any offers to lower your bill"}
    return None
