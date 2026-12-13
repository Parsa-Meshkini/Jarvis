"""Spoken lines Jarvis synthesised with ElevenLabs, cached as mp3 files.

Twilio fetches each file during the call, after which only repeated phrases
are worth keeping. The text can include names, times and phone numbers, so
files nobody has used in AUDIO_KEEP_DAYS are deleted.
"""
import logging
import time
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)

# A synthesis still being written; anything this old was abandoned.
PART_MAX_AGE = 3600


def audio_dir() -> Path:
    path = Path(settings.AUDIO_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def touch(path: Path) -> None:
    """Mark a cached file as just used, so cleanup keeps common phrases."""
    try:
        path.touch()
    except OSError:
        pass


def clean(now: float | None = None) -> int:
    """Delete mp3s unused for AUDIO_KEEP_DAYS and stale partial files. Returns how many were removed."""
    now = now or time.time()
    keep = max(settings.AUDIO_KEEP_DAYS, 1) * 24 * 3600
    removed = 0
    for path in audio_dir().iterdir():
        if path.suffix not in (".mp3", ".part") or not path.is_file():
            continue
        try:
            age = now - path.stat().st_mtime
            if age > (keep if path.suffix == ".mp3" else PART_MAX_AGE):
                path.unlink()
                removed += 1
        except OSError as exc:
            logger.warning("Could not remove cached audio %s: %s", path.name, exc)
    if removed:
        logger.info("Removed %d old audio files", removed)
    return removed
