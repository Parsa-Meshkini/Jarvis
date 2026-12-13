import os
import time

from app.core.config import settings
from app.services import audio_cache
from app.workers import agent_worker


def _file(directory, name, age_seconds):
    path = directory / name
    path.write_bytes(b"ID3")
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return path


def test_clean_removes_old_audio_and_abandoned_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDIO_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "AUDIO_KEEP_DAYS", 7)
    day = 24 * 3600
    fresh = _file(tmp_path, "a" * 32 + ".mp3", 2 * day)
    old = _file(tmp_path, "b" * 32 + ".mp3", 8 * day)
    writing = _file(tmp_path, "c" * 32 + ".part", 60)
    abandoned = _file(tmp_path, "d" * 32 + ".part", 2 * 3600)
    other = _file(tmp_path, "notes.txt", 30 * day)

    assert audio_cache.clean() == 2
    assert fresh.exists() and writing.exists() and other.exists()
    assert not old.exists() and not abandoned.exists()


def test_reused_audio_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDIO_DIR", str(tmp_path))
    common = _file(tmp_path, "e" * 32 + ".mp3", 30 * 24 * 3600)
    audio_cache.touch(common)
    assert audio_cache.clean() == 0 and common.exists()


async def test_worker_job_runs_the_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AUDIO_DIR", str(tmp_path))
    _file(tmp_path, "f" * 32 + ".mp3", 30 * 24 * 3600)
    assert await agent_worker.clean_audio({}) == 1
    assert any(job.coroutine is agent_worker.clean_audio for job in agent_worker.WorkerSettings.cron_jobs)
