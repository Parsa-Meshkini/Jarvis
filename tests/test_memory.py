from tests.conftest import make_user


async def test_memory_crud(client, user):
    _, headers = user
    assert (await client.get("/memory", headers=headers)).json() == {"preferences": {}}

    res = await client.post("/memory", json={"key": "Preferred Time", "value": " morning "}, headers=headers)
    assert res.json() == {"status": "saved", "key": "preferred_time", "value": "morning"}
    await client.post("/memory", json={"key": "preferred_time", "value": "evening"}, headers=headers)
    await client.post("/memory", json={"key": "location", "value": "Ottawa, ON"}, headers=headers)

    prefs = (await client.get("/memory", headers=headers)).json()["preferences"]
    assert prefs == {"preferred_time": "evening", "location": "Ottawa, ON"}

    assert (await client.delete("/memory/location", headers=headers)).status_code == 200
    assert (await client.delete("/memory/location", headers=headers)).status_code == 404
    assert "location" not in (await client.get("/memory", headers=headers)).json()["preferences"]


async def test_memory_validation(client, user):
    _, headers = user
    assert (await client.post("/memory", json={"key": "bad-key!", "value": "x"}, headers=headers)).status_code == 422
    assert (await client.post("/memory", json={"key": "name", "value": "  "}, headers=headers)).status_code == 422
    assert (await client.post("/memory", json={"key": "name", "value": "x" * 501}, headers=headers)).status_code == 422


async def test_memory_is_private_per_user(client, user):
    _, ada = user
    _, bob = await make_user(client, name="Bob", email="bob@example.com")
    await client.post("/memory", json={"key": "name", "value": "Ada"}, headers=ada)
    assert (await client.get("/memory", headers=bob)).json()["preferences"] == {}
    assert (await client.delete("/memory/name", headers=bob)).status_code == 404


async def test_memory_requires_auth(client):
    assert (await client.get("/memory")).status_code == 401
