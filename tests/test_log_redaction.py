import logging

from app.core.logging import RedactSecrets, redact


def test_redact_secret_urls():
    assert redact("GET /calendar/abcDEF_123-xyz.ics HTTP/1.1") == "GET /calendar/<redacted>.ics HTTP/1.1"
    assert redact("/auth/google/callback?code=4/0Ab&state=eyJ") == "/auth/google/callback?<redacted>"
    assert redact("GET /tasks?limit=30") == "GET /tasks?limit=30"


def test_access_log_records_are_redacted(caplog):
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("1.2.3.4:5", "GET", "/calendar/s3cret-token.ics", "1.1", 200), None)
    RedactSecrets().filter(record)
    assert "s3cret" not in record.getMessage() and "/calendar/<redacted>.ics" in record.getMessage()


def test_filter_is_installed_on_the_access_logger():
    import app.main  # noqa: F401  (sets up logging)
    assert any(isinstance(f, RedactSecrets) for f in logging.getLogger("uvicorn.access").filters)
