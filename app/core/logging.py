import logging
import re

from app.core.config import settings

# Secrets that travel in URLs: the private calendar feed token, and Google's
# one-time sign-in code and state on the OAuth callback.
_SECRET_URLS = (
    (re.compile(r"(/calendar/)[^/?\s]+(\.ics)"), r"\1<redacted>\2"),
    (re.compile(r"(/auth/google/callback\?)\S*"), r"\1<redacted>"),
)


def redact(text: str) -> str:
    for pattern, replacement in _SECRET_URLS:
        text = pattern.sub(replacement, text)
    return text


class RedactSecrets(logging.Filter):
    """Keeps secret URL parts out of access logs (uvicorn passes the path in record.args)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.msg, str):
            record.msg = redact(record.msg)
        return True


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.DEBUG if settings.DEBUG else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Third-party clients are noisy at INFO.
    for name in ("httpx", "httpcore", "twilio.http_client", "googleapiclient.discovery_cache"):
        logging.getLogger(name).setLevel(logging.WARNING)
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactSecrets) for f in access.filters):
        access.addFilter(RedactSecrets())
