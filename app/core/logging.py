import logging

from app.core.config import settings


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.DEBUG if settings.DEBUG else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Third-party clients are noisy at INFO.
    for name in ("httpx", "httpcore", "twilio.http_client", "googleapiclient.discovery_cache"):
        logging.getLogger(name).setLevel(logging.WARNING)
