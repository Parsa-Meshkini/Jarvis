import json
import logging
from functools import lru_cache

from openai import AsyncOpenAI

from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    def __init__(self, message: str, rate_limited: bool = False):
        super().__init__(message)
        self.rate_limited = rate_limited


@lru_cache(maxsize=1)
def _client() -> AsyncOpenAI:
    # The SDK defaults (10 minute timeout, 2 retries) could stall a task for half an
    # hour, and replies during a live call have to arrive within Twilio's 15 seconds.
    return AsyncOpenAI(api_key=settings.OPENAI_API_KEY, timeout=settings.OPENAI_TIMEOUT_SECONDS, max_retries=1)


async def _chat(messages: list[dict], *, max_tokens: int, temperature: float, json_mode: bool) -> str:
    if not settings.openai_configured:
        raise LLMError("OPENAI_API_KEY is not set")
    try:
        response = await _client().chat.completions.create(
            model=settings.OPENAI_MODEL,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            **({"response_format": {"type": "json_object"}} if json_mode else {}),
        )
    except Exception as exc:
        text = str(exc)
        limited = "429" in text or "rate limit" in text.lower() or "quota" in text.lower()
        logger.error("OpenAI request failed: %s", text)
        raise LLMError(
            "The AI service is rate limited, try again in a moment" if limited else f"AI request failed: {text}",
            rate_limited=limited,
        ) from exc
    return (response.choices[0].message.content or "").strip()


def _parse_json(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}") + 1
        if start == -1 or end <= start:
            raise LLMError("The AI returned something that was not JSON")
        try:
            data = json.loads(text[start:end])
        except json.JSONDecodeError as exc:
            raise LLMError("The AI returned malformed JSON") from exc
    if not isinstance(data, dict):
        raise LLMError("The AI returned JSON that was not an object")
    return data


async def complete_json(system: str, user: str, *, max_tokens: int = 800, temperature: float = 0.1) -> dict:
    text = await _chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=max_tokens,
        temperature=temperature,
        json_mode=True,
    )
    return _parse_json(text)


async def complete_chat(messages: list[dict], *, max_tokens: int = 150, temperature: float = 0.6) -> str:
    return await _chat(messages, max_tokens=max_tokens, temperature=temperature, json_mode=False)
