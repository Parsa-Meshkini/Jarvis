import httpx
import pytest
import respx
from openai import AsyncOpenAI

from app.core.config import settings
from app.services import llm_service
from app.services.llm_service import LLMError, complete_chat, complete_json

URL = "https://api.openai.com/v1/chat/completions"


def reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "created": 0, "model": "gpt-4o-mini",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
    })


@pytest.fixture(autouse=True)
def openai_key(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    real = llm_service._client
    real.cache_clear()
    yield
    real.cache_clear()


@pytest.fixture(autouse=True)
def plain_http_client(monkeypatch, request):
    """Newer SDKs wrap httpx in their own client, which respx doesn't intercept;
    hand the SDK a plain httpx client with the same settings so the mocks apply."""
    if request.node.name == "test_client_has_a_short_timeout_and_one_retry":
        return
    real = llm_service._client

    def client():
        built = real()
        return AsyncOpenAI(api_key=built.api_key, timeout=built.timeout, max_retries=built.max_retries,
                           http_client=httpx.AsyncClient())
    monkeypatch.setattr(llm_service, "_client", client)


def test_client_has_a_short_timeout_and_one_retry():
    client = llm_service._client()
    assert client.timeout == settings.OPENAI_TIMEOUT_SECONDS == 12
    assert client.max_retries == 1


@respx.mock
async def test_chat_and_json_replies():
    respx.post(URL).mock(return_value=reply("  Sure, 3pm works.  "))
    assert await complete_chat([{"role": "user", "content": "hi"}]) == "Sure, 3pm works."

    route = respx.post(URL).mock(return_value=reply('{"goal": "Book a haircut", "steps": []}'))
    assert await complete_json("system", "user") == {"goal": "Book a haircut", "steps": []}
    assert b'"response_format":{"type":"json_object"}' in route.calls.last.request.content


@respx.mock
async def test_json_wrapped_in_text_is_still_read():
    respx.post(URL).mock(return_value=reply('Here you go:\n```json\n{"ok": true}\n```'))
    assert await complete_json("s", "u") == {"ok": True}


@pytest.mark.parametrize("content, message", [
    ("no json here", "not JSON"),
    ("{broken: json}", "malformed JSON"),
    ("[1, 2, 3]", "not an object"),
])
@respx.mock
async def test_bad_json_is_an_llm_error(content, message):
    respx.post(URL).mock(return_value=reply(content))
    with pytest.raises(LLMError, match=message):
        await complete_json("s", "u")


@respx.mock
async def test_rate_limits_are_reported_as_such():
    respx.post(URL).mock(return_value=httpx.Response(429, json={"error": {"message": "Rate limit reached"}}))
    with pytest.raises(LLMError) as err:
        await complete_chat([{"role": "user", "content": "hi"}])
    assert err.value.rate_limited is True
    assert str(err.value) == "The AI service is rate limited, try again in a moment"


@respx.mock
async def test_other_failures_are_llm_errors():
    respx.post(URL).mock(return_value=httpx.Response(400, json={"error": {"message": "Bad model"}}))
    with pytest.raises(LLMError) as err:
        await complete_chat([{"role": "user", "content": "hi"}])
    assert err.value.rate_limited is False and "AI request failed" in str(err.value)


async def test_no_key_means_no_request(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    with pytest.raises(LLMError, match="OPENAI_API_KEY is not set"):
        await complete_chat([{"role": "user", "content": "hi"}])
