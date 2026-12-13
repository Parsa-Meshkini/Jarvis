"""Choosing Jarvis's voice (ElevenLabs premade voices) and the free-plan allowance."""
import httpx
import pytest
import respx

from app.core.config import settings
from app.services import voices
from tests.conftest import make_user

VOICES = {"voices": [
    {"voice_id": "v-eric", "name": "Eric - Smooth, Trustworthy", "category": "premade", "preview_url": "https://p/eric.mp3",
     "labels": {"gender": "male", "accent": "american", "age": "middle_aged"}},
    {"voice_id": "v-aria", "name": "Aria - Expressive", "category": "premade", "labels": {"gender": "female"}},
    {"voice_id": "v-clone", "name": "My cloned voice", "category": "cloned", "labels": {}},
]}


@pytest.fixture(autouse=True)
def elevenlabs(monkeypatch):
    monkeypatch.setattr(settings, "ELEVENLABS_API_KEY", "xi-test")
    voices._cache.update(at=0.0, voices=[])
    yield
    voices._cache.update(at=0.0, voices=[])


@respx.mock
async def test_only_premade_voices_sorted_and_described():
    route = respx.get(f"{voices.API}/voices").mock(return_value=httpx.Response(200, json=VOICES))
    listed = await voices.list_voices()
    assert [v["voice_id"] for v in listed] == ["v-aria", "v-eric"]
    eric = listed[1]
    assert (eric["name"], eric["style"], eric["accent"], eric["age"]) == ("Eric", "Smooth, Trustworthy", "american",
                                                                          "middle aged")
    assert route.calls.last.request.headers["xi-api-key"] == "xi-test"

    # Cached for an hour: no second request.
    await voices.list_voices()
    assert route.call_count == 1


@respx.mock
async def test_elevenlabs_down_keeps_the_last_list():
    respx.get(f"{voices.API}/voices").mock(return_value=httpx.Response(200, json=VOICES))
    first = await voices.list_voices()
    voices._cache["at"] = 0.0  # expired
    respx.get(f"{voices.API}/voices").mock(side_effect=httpx.ConnectError("down"))
    assert await voices.list_voices() == first


async def test_no_key_means_no_voices_and_no_usage(monkeypatch):
    monkeypatch.setattr(settings, "ELEVENLABS_API_KEY", "")
    assert await voices.list_voices() == []
    assert await voices.usage() is None


@respx.mock
async def test_usage():
    respx.get(f"{voices.API}/user/subscription").mock(return_value=httpx.Response(200, json={
        "tier": "free", "character_count": 1051, "character_limit": 10000}))
    assert await voices.usage() == {"plan": "free", "used": 1051, "limit": 10000}
    respx.get(f"{voices.API}/user/subscription").mock(side_effect=httpx.ConnectError("down"))
    assert await voices.usage() is None


@respx.mock
async def test_choose_a_voice_through_the_api(client, monkeypatch):
    respx.get(f"{voices.API}/voices").mock(return_value=httpx.Response(200, json=VOICES))
    respx.get(f"{voices.API}/user/subscription").mock(return_value=httpx.Response(200, json={}))
    monkeypatch.setattr(settings, "ELEVENLABS_VOICE_ID", "v-default")
    user, headers = await make_user(client)

    listed = (await client.get("/voices", headers=headers)).json()
    assert listed["selected"] == "v-default" and len(listed["voices"]) == 2

    assert (await client.put("/voices/selected", json={"voice_id": "v-eric"}, headers=headers)).status_code == 200
    assert await voices.voice_for(user["id"]) == "v-eric"
    assert (await client.get("/voices", headers=headers)).json()["selected"] == "v-eric"

    # Cloned or unknown voices can't be picked.
    for voice_id in ("v-clone", "nope"):
        res = await client.put("/voices/selected", json={"voice_id": voice_id}, headers=headers)
        assert res.status_code == 422


async def test_voice_for_unknown_users_is_the_default(monkeypatch):
    monkeypatch.setattr(settings, "ELEVENLABS_VOICE_ID", "v-default")
    assert await voices.voice_for(None) == "v-default"
    assert await voices.voice_for("not-a-uuid") == "v-default"
