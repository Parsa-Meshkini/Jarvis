import httpx
import respx

from app.core.config import settings
from app.tools.travel import ROUTE_MATRIX, estimate, travel_matrix, travel_mode

QUEEN = {"address": "1 Queen St W, Toronto", "location": {"lat": 43.6525, "lng": -79.3817}}
KING = {"address": "200 King St W, Toronto", "location": {"lat": 43.6466, "lng": -79.3871}}


# ── travel ────────────────────────────────────────────────────────────────────

def test_travel_mode_understands_everyday_words():
    assert travel_mode("walking") == "walk"
    assert travel_mode("TTC") == "transit"
    assert travel_mode("hovercraft") == "drive"
    assert travel_mode(None) == "drive"


def test_estimates_are_marked():
    straight = estimate(QUEEN, KING)
    assert straight["estimated"] and straight["source"] == "straight_line"
    assert 0.8 < straight["km"] < 1.2 and 1 <= straight["minutes"] <= 5
    assert estimate(QUEEN, KING, "walk")["minutes"] > straight["minutes"]
    flat = estimate({"address": "somewhere"}, {"address": "elsewhere"})
    assert flat == {"minutes": 15, "km": None, "estimated": True, "source": "flat"}


async def test_travel_without_maps_key_is_estimated():
    matrix = await travel_matrix([QUEEN, KING])
    assert matrix[0][0]["minutes"] == 0
    assert matrix[0][1]["estimated"] and matrix[1][0]["source"] == "straight_line"


async def test_travel_uses_routes_api(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_MAPS_API_KEY", "key")
    with respx.mock:
        route = respx.post(ROUTE_MATRIX).mock(return_value=httpx.Response(200, json=[
            {"originIndex": 0, "destinationIndex": 1, "duration": "420s", "distanceMeters": 1900,
             "condition": "ROUTE_EXISTS"},
            {"originIndex": 1, "destinationIndex": 0, "condition": "ROUTE_NOT_FOUND"},
            {"originIndex": 0, "destinationIndex": 0, "duration": "0s", "distanceMeters": 0,
             "condition": "ROUTE_EXISTS"},
        ]))
        matrix = await travel_matrix([QUEEN, KING], "drive")
    request = route.calls[0].request
    assert request.headers["X-Goog-Api-Key"] == "key"
    sent = httpx.Response(200, content=request.content).json()
    assert sent["travelMode"] == "DRIVE" and sent["routingPreference"] == "TRAFFIC_UNAWARE"
    assert sent["origins"][0]["waypoint"]["location"]["latLng"] == {"latitude": 43.6525, "longitude": -79.3817}
    assert matrix[0][1] == {"minutes": 7, "km": 1.9, "estimated": False, "source": "routes"}
    # No route for that pair: estimated instead of failing.
    assert matrix[1][0]["estimated"] and matrix[1][0]["source"] == "straight_line"


async def test_travel_falls_back_when_routes_api_is_off(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_MAPS_API_KEY", "key")
    with respx.mock:
        respx.post(ROUTE_MATRIX).mock(return_value=httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}}))
        matrix = await travel_matrix([QUEEN, KING], "walk")
    assert matrix[0][1]["estimated"] and matrix[0][1]["source"] == "straight_line"
