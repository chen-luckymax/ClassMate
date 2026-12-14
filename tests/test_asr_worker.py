from __future__ import annotations

import json
from pathlib import Path

from classmate.asr_worker import ASRWorker, cache_key
from classmate.config import Settings
from classmate.models import SubtitleCue
from classmate.utils import atomic_write_json


def test_cache_key_is_stable_and_content_sensitive(tmp_path: Path) -> None:
    video = tmp_path / "lecture.mp4"
    video.write_bytes(b"a" * 1024)
    settings = Settings(data_dir=tmp_path / "data", whisper_model="large-v3-turbo", asr_compute_type="int8")
    first = cache_key(video_path=video, settings=settings, language="zh", hotwords="结构体", beam_size=1)
    second = cache_key(video_path=video, settings=settings, language="zh", hotwords="结构体", beam_size=1)
    assert first == second
    video.write_bytes(b"a" * 1024 + b"changed")
    third = cache_key(video_path=video, settings=settings, language="zh", hotwords="结构体", beam_size=1)
    assert third != first


def test_worker_returns_cache_without_loading_model(tmp_path: Path) -> None:
    data = tmp_path / "data"
    video = tmp_path / "lecture.mp4"
    video.write_bytes(b"fake video bytes")
    settings = Settings(data_dir=data, whisper_model="large-v3-turbo", asr_compute_type="int8")
    key = cache_key(video_path=video, settings=settings, language="zh", hotwords="", beam_size=1)
    cache_file = data / "asr_cache" / f"{key}.json"
    atomic_write_json(
        cache_file,
        {"cues": [SubtitleCue(0.0, 1.2, "结构体").to_dict()], "meta": {"model": "cache"}},
    )
    worker = ASRWorker(settings)
    started = worker.start_job({"video_path": str(video), "language": "zh", "hotwords": "", "beam_size": 1})
    assert started["cached"] is True
    job = worker._job(started["job_id"])
    assert job is not None
    assert job["status"] == "done"
    assert job["cached"] is True
    assert job["cues"][0]["text"] == "结构体"
