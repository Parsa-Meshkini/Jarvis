"""Works out the public HTTPS URL that Twilio uses to reach this API."""
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_discovered: str = ""


async def get_public_url() -> str:
    global _discovered
    explicit = settings.PUBLIC_URL or settings.NGROK_URL
    if explicit:
        return explicit.rstrip("/")
    if _discovered:
        return _discovered

    for base in filter(None, (u.strip() for u in settings.NGROK_API_URLS.split(","))):
        try:
            async with httpx.AsyncClient(timeout=2) as client:
                res = await client.get(f"{base}/api/tunnels")
            for tunnel in res.json().get("tunnels", []):
                if tunnel.get("proto") == "https":
                    _discovered = tunnel["public_url"].rstrip("/")
                    logger.info("Discovered public URL via ngrok: %s", _discovered)
                    return _discovered
        except Exception:
            continue
    return ""
