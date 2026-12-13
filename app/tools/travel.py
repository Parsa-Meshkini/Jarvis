"""Travel time between places, for planning a day of errands.

Uses the Google Routes API (Compute Route Matrix) with GOOGLE_MAPS_API_KEY.
Traffic-unaware routes are the Essentials SKU, which has a free monthly
allowance; a day plan needs at most 25 elements.

When the Routes API can't answer (no key, API not enabled, a network error,
or no route for a pair) the time is estimated instead: straight-line distance
from the places' coordinates at a typical city speed, or a flat guess when
there are no coordinates. Every estimate is marked "estimated": True.
"""
import logging
import math

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

ROUTE_MATRIX = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
FIELD_MASK = "originIndex,destinationIndex,duration,distanceMeters,condition"

MODES = {"drive": "DRIVE", "walk": "WALK", "bicycle": "BICYCLE", "transit": "TRANSIT"}
# Rough door-to-door speeds in a city, km/h.
SPEEDS = {"drive": 25, "walk": 4.5, "bicycle": 14, "transit": 16}
# Roads are rarely straight.
DETOUR = 1.3
FLAT_MINUTES = 15


def travel_mode(value: str | None) -> str:
    text = (value or "").strip().lower()
    aliases = {"car": "drive", "driving": "drive", "walking": "walk", "foot": "walk", "bike": "bicycle",
               "cycling": "bicycle", "transit": "transit", "ttc": "transit", "bus": "transit", "subway": "transit"}
    text = aliases.get(text, text)
    return text if text in MODES else "drive"


def _km_between(a: dict, b: dict) -> float:
    """Great-circle distance between two {"lat", "lng"} points."""
    lat1, lat2 = math.radians(a["lat"]), math.radians(b["lat"])
    dlat, dlng = lat2 - lat1, math.radians(b["lng"] - a["lng"])
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def estimate(a: dict, b: dict, mode: str = "drive") -> dict:
    """Travel from place a to place b without asking Google."""
    if a.get("location") and b.get("location"):
        km = _km_between(a["location"], b["location"]) * DETOUR
        return {"minutes": max(1, math.ceil(km / SPEEDS[mode] * 60)), "km": round(km, 1),
                "estimated": True, "source": "straight_line"}
    return {"minutes": FLAT_MINUTES, "km": None, "estimated": True, "source": "flat"}


def _waypoint(place: dict) -> dict:
    point = place.get("location")
    if point:
        return {"waypoint": {"location": {"latLng": {"latitude": point["lat"], "longitude": point["lng"]}}}}
    return {"waypoint": {"address": place.get("address") or ""}}


def _seconds(duration: str | None) -> int | None:
    try:
        return int(float(str(duration).rstrip("s")))
    except (TypeError, ValueError):
        return None


async def _route_matrix(places: list[dict], mode: str) -> dict[tuple[int, int], dict]:
    body = {
        "origins": [_waypoint(p) for p in places],
        "destinations": [_waypoint(p) for p in places],
        "travelMode": MODES[mode],
    }
    if mode == "drive":
        body["routingPreference"] = "TRAFFIC_UNAWARE"
    async with httpx.AsyncClient(timeout=10) as client:
        res = await client.post(
            ROUTE_MATRIX,
            headers={"X-Goog-Api-Key": settings.GOOGLE_MAPS_API_KEY, "X-Goog-FieldMask": FIELD_MASK},
            json=body,
        )
    res.raise_for_status()
    routes = {}
    for element in res.json():
        seconds = _seconds(element.get("duration"))
        if element.get("condition") != "ROUTE_EXISTS" or seconds is None:
            continue
        meters = element.get("distanceMeters")
        routes[(element.get("originIndex", 0), element.get("destinationIndex", 0))] = {
            "minutes": max(1, math.ceil(seconds / 60)),
            "km": round(meters / 1000, 1) if meters is not None else None,
            "estimated": False, "source": "routes",
        }
    return routes


async def travel_matrix(places: list[dict], mode: str = "drive") -> list[list[dict]]:
    """matrix[i][j] is the trip from places[i] to places[j].

    Each place is {"address", "location"}; each trip is {"minutes", "km", "estimated", "source"}.
    """
    mode = travel_mode(mode)
    routes: dict[tuple[int, int], dict] = {}
    routable = [p for p in places if p.get("location") or p.get("address")]
    if settings.maps_configured and len(places) > 1 and len(routable) == len(places):
        try:
            routes = await _route_matrix(places, mode)
        except (httpx.HTTPError, ValueError) as exc:
            logger.info("Routes API unavailable, estimating travel times: %s", exc)

    zero = {"minutes": 0, "km": 0.0, "estimated": False, "source": "same_place"}
    return [
        [zero if i == j else routes.get((i, j)) or estimate(a, b, mode) for j, b in enumerate(places)]
        for i, a in enumerate(places)
    ]
