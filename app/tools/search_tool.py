"""search_places, find local businesses with Google Maps.

Uses Places API (New) text search, which returns phone numbers in one request.
Falls back to the legacy Geocoding + Nearby Search + Place Details APIs for
keys that only have the legacy APIs enabled.
"""
import logging

import httpx

from app.agents.memory import build_user_context
from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_RESULTS = 5

PLACES_TEXT_SEARCH = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ",".join(
    f"places.{f}"
    for f in (
        "id", "displayName", "formattedAddress", "rating", "userRatingCount",
        "nationalPhoneNumber", "internationalPhoneNumber", "currentOpeningHours.openNow", "googleMapsUri",
        "location",
    )
)
LEGACY_GEOCODE = "https://maps.googleapis.com/maps/api/geocode/json"
LEGACY_NEARBY = "https://maps.googleapis.com/maps/api/place/nearbysearch/json"
LEGACY_DETAILS = "https://maps.googleapis.com/maps/api/place/details/json"


class _NewApiUnavailable(Exception):
    pass


def _point(raw: dict | None) -> dict | None:
    """{"lat", "lng"} from either API's location shape, used for travel estimates."""
    if not raw:
        return None
    lat, lng = raw.get("latitude", raw.get("lat")), raw.get("longitude", raw.get("lng"))
    return {"lat": lat, "lng": lng} if lat is not None and lng is not None else None


async def _search_new_api(client: httpx.AsyncClient, query: str, location: str) -> list[dict]:
    res = await client.post(
        PLACES_TEXT_SEARCH,
        headers={"X-Goog-Api-Key": settings.GOOGLE_MAPS_API_KEY, "X-Goog-FieldMask": FIELD_MASK},
        json={"textQuery": f"{query} near {location}", "maxResultCount": MAX_RESULTS},
    )
    if res.status_code in (403, 404):
        raise _NewApiUnavailable(res.text[:200])
    res.raise_for_status()
    return [
        {
            "name":         p.get("displayName", {}).get("text"),
            "address":      p.get("formattedAddress"),
            "rating":       p.get("rating"),
            "reviews":      p.get("userRatingCount"),
            "phone_number": p.get("internationalPhoneNumber") or p.get("nationalPhoneNumber"),
            "open_now":     p.get("currentOpeningHours", {}).get("openNow"),
            "maps_url":     p.get("googleMapsUri"),
            "place_id":     p.get("id"),
            "location":     _point(p.get("location")),
        }
        for p in res.json().get("places", [])
    ]


async def _search_legacy_api(client: httpx.AsyncClient, query: str, location: str) -> list[dict]:
    key = settings.GOOGLE_MAPS_API_KEY
    geo = (await client.get(LEGACY_GEOCODE, params={"address": location, "key": key})).json()
    if not geo.get("results"):
        raise RuntimeError(f"Could not find the location '{location}' ({geo.get('status', 'no results')})")
    point = geo["results"][0]["geometry"]["location"]

    nearby = (await client.get(
        LEGACY_NEARBY,
        params={"location": f"{point['lat']},{point['lng']}", "radius": 3000, "keyword": query, "key": key},
    )).json()
    if nearby.get("status") not in ("OK", "ZERO_RESULTS"):
        raise RuntimeError(f"Places search failed: {nearby.get('status')} {nearby.get('error_message', '')}".strip())

    places = []
    for p in nearby.get("results", [])[:MAX_RESULTS]:
        places.append({
            "name":         p.get("name"),
            "address":      p.get("vicinity"),
            "rating":       p.get("rating"),
            "reviews":      p.get("user_ratings_total"),
            "phone_number": None,
            "open_now":     p.get("opening_hours", {}).get("open_now"),
            "maps_url":     f"https://www.google.com/maps/place/?q=place_id:{p.get('place_id')}",
            "place_id":     p.get("place_id"),
            "location":     _point(p.get("geometry", {}).get("location")),
        })

    # Nearby Search has no phone numbers; look up the top pick only.
    if places:
        details = (await client.get(
            LEGACY_DETAILS,
            params={"place_id": places[0]["place_id"], "fields": "international_phone_number,formatted_phone_number", "key": key},
        )).json().get("result", {})
        places[0]["phone_number"] = details.get("international_phone_number") or details.get("formatted_phone_number")
    return places


async def search_places(params: dict) -> dict:
    query = (params.get("query") or params.get("service") or "").strip() or "business"
    location = (params.get("location") or "").strip()
    if not location:
        # The planner usually passes it, but don't depend on that.
        location = (await build_user_context(params.get("user_id")))["location"]

    if not settings.maps_configured:
        results = [
            {"name": f"Sample {query.title()} Co.", "address": f"123 Queen St W, {location}", "rating": 4.8,
             "reviews": 212, "phone_number": None, "open_now": True, "maps_url": None, "place_id": "sample-1"},
            {"name": f"The {query.title()} Studio", "address": f"456 King St W, {location}", "rating": 4.6,
             "reviews": 98, "phone_number": None, "open_now": None, "maps_url": None, "place_id": "sample-2"},
        ]
        return {
            "status": "success", "simulated": True, "query": query, "location": location,
            "results": results, "top_pick": results[0],
            "message": "Sample results, set GOOGLE_MAPS_API_KEY for real search",
        }

    async with httpx.AsyncClient(timeout=10) as client:
        try:
            results = await _search_new_api(client, query, location)
        except _NewApiUnavailable as exc:
            logger.info("Places API (New) unavailable for this key, using legacy API: %s", exc)
            results = await _search_legacy_api(client, query, location)

    top = results[0] if results else None
    return {
        "status": "success" if results else "no_results",
        "query": query,
        "location": location,
        "results": results,
        "top_pick": top,
        "message": f"Found {len(results)} places for '{query}' near {location}" if results
                   else f"No places found for '{query}' near {location}",
    }
