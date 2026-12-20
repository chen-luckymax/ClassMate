"""Short-audio protocol tests for the persistent ASR worker.

No real microphone or Whisper model: the model is a fake that records how it was
called, and the worker dispatches short jobs on its own serial queue. Video
transcription, the content fingerprint cache, health check and auth are covered
by the existing ``test_asr_worker.py`` / ``test_scanner.py`` suites; here we
only exercise the short-voice path and its fallback.
"""

from __future__ import annotations

import base64
import io
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

from classmate import asr_worker, live, scanner, voice_input
from classmate.asr_worker import ASRWorker
from classmate.config import Settings


class _FakeSegment:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeModel:
    def __init__(self, transcript: str = "测试结果") -> None:
        self.transcript = transcript
        self.calls: list[tuple[int, dict]] = []
        self.active = 0
        self.max_active = 0

    def transcribe(self, audio: np.ndarray, **kwargs):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.01)
            self.calls.append((int(audio.size), kwargs))
            return [_FakeSegment(self.transcript)], None
        finally:
            self.active -= 1


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        whisper_model="tiny-test",
        voice_model="",
        asr_compute_type="int8",
    )


def _patch_model(monkeypatch: pytest.MonkeyPatch, model: _FakeModel) -> None:
    def fake_loader(settings, device, compute_type):
        scanner._WHISPER_CACHE[(settings.whisper_model, device, compute_type)] = model
        return model

    monkeypatch.setattr(scanner, "_asr_candidates", lambda _s: [("cpu", "int8")])
    monkeypatch.setattr(scanner, "_load_whisper_model", fake_loader)


def _wait_job(worker: ASRWorker, job_id: str, timeout: float = 3.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = worker._job(job_id)
        if job is not None and job.get("status") in {"done", "error"}:
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


def _wav_bytes(samples: np.ndarray, rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.astype("<i2").tobytes())
    return buffer.getvalue()


def test_short_pcm_job_transcribes_via_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _FakeModel("你好 世界")
    _patch_model(monkeypatch, model)
    worker = ASRWorker(_settings(tmp_path))

    audio = np.full(1600, 0.1, dtype=np.float32)
    payload = {
        "audio_format": "pcm_f32",
        "audio": base64.b64encode(audio.tobytes()).decode("ascii"),
        "sample_rate": 16000,
        "language": "zh",
        "hotwords": "Go",
    }
    started = worker.start_short_job(payload)
    job = _wait_job(worker, started["job_id"])

    assert job["status"] == "done"
    assert job["text"] == "你好 世界"
    size, kwargs = model.calls[0]
    assert size == 1600
    assert kwargs["language"] == "zh"
    assert kwargs["initial_prompt"] == "Go"
    assert kwargs["without_timestamps"] is True


def test_short_wav_payload_is_decoded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _FakeModel("WAV 语音")
    _patch_model(monkeypatch, model)
    worker = ASRWorker(_settings(tmp_path))

    wav = _wav_bytes(np.full(1600, 0.2, dtype=np.float32))
    payload = {
        "audio_format": "wav",
        "audio": base64.b64encode(wav).decode("ascii"),
        "language": "auto",
        "hotwords": "",
    }
    started = worker.start_short_job(payload)
    job = _wait_job(worker, started["job_id"])

    assert job["status"] == "done"
    assert job["text"] == "WAV 语音"
    # Auto-detect keeps the in-process Chinese default.
    assert model.calls[0][1]["language"] == "zh"


def test_short_jobs_run_serially(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _FakeModel("并发")
    _patch_model(monkeypatch, model)
    worker = ASRWorker(_settings(tmp_path))

    job_ids = []
    for _ in range(5):
        audio = np.full(1600, 0.1, dtype=np.float32)
        payload = {
            "audio_format": "pcm_f32",
            "audio": base64.b64encode(audio.tobytes()).decode("ascii"),
            "sample_rate": 16000,
        }
        job_ids.append(worker.start_short_job(payload)["job_id"])

    for job_id in job_ids:
        job = _wait_job(worker, job_id)
        assert job["status"] == "done"
    assert model.calls.__len__() == 5
    # The decode lock must never let two short jobs enter the model at once.
    assert model.max_active == 1


def test_short_job_records_model_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_audio, **_kwargs):
        raise RuntimeError("decode boom")

    settings = _settings(tmp_path)
    monkeypatch.setattr(scanner, "_asr_candidates", lambda _s: [("cpu", "int8")])
    monkeypatch.setattr(
        scanner, "_load_whisper_model", lambda _s, _d, _c: type("M", (), {"transcribe": staticmethod(boom)})()
    )
    worker = ASRWorker(settings)

    audio = np.full(1600, 0.1, dtype=np.float32)
    payload = {
        "audio_format": "pcm_f32",
        "audio": base64.b64encode(audio.tobytes()).decode("ascii"),
        "sample_rate": 16000,
    }
    started = worker.start_short_job(payload)
    job = _wait_job(worker, started["job_id"])

    assert job["status"] == "error"
    assert "decode boom" in job["error"]


def test_warmup_loads_model_without_transcribing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _FakeModel("预热")
    _patch_model(monkeypatch, model)
    worker = ASRWorker(_settings(tmp_path))

    result = worker.warmup("tiny-test")
    assert result["ok"] is True
    assert result["loaded"] is True
    assert model.calls == []


def test_invalid_payload_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _FakeModel("不应被调用")
    _patch_model(monkeypatch, model)
    worker = ASRWorker(_settings(tmp_path))

    bad_payloads = [
        {"audio_format": "pcm_f32", "audio": "@@@not-base64@@@"},
        {"audio_format": "mp3", "audio": base64.b64encode(b"x").decode("ascii")},
        {"audio_format": "pcm_f32", "audio": base64.b64encode(b"").decode("ascii")},
        {"audio_format": "pcm_f32", "audio": ""},
    ]
    for payload in bad_payloads:
        with pytest.raises(ValueError):
            worker.start_short_job(payload)
    assert model.calls == []

    # A PCM byte count that is not a whole float32 reaches the job and errors
    # out instead of crashing the dispatcher.
    odd = {
        "audio_format": "pcm_f32",
        "audio": base64.b64encode(b"abc").decode("ascii"),
        "sample_rate": 16000,
    }
    started = worker.start_short_job(odd)
    job = _wait_job(worker, started["job_id"])
    assert job["status"] == "error"
    assert "PCM" in job["error"]


def test_short_job_does_not_write_video_fingerprint_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _FakeModel("缓存隔离")
    _patch_model(monkeypatch, model)
    settings = _settings(tmp_path)
    worker = ASRWorker(settings)

    audio = np.full(1600, 0.1, dtype=np.float32)
    payload = {
        "audio_format": "pcm_f32",
        "audio": base64.b64encode(audio.tobytes()).decode("ascii"),
        "sample_rate": 16000,
    }
    started = worker.start_short_job(payload)
    job = _wait_job(worker, started["job_id"])

    assert job["status"] == "done"
    cache_dir = settings.data_dir / "asr_cache"
    if cache_dir.exists():
        assert list(cache_dir.glob("*.json")) == []


# -- client-side fallback (worker down -> in-process) -----------------------


def test_transcribe_audio_falls_back_when_worker_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, int] = {}

    def fake_load(_settings):
        return "fake-model"

    def fake_transcribe(model, audio, sample_rate, hotwords):
        seen.update(size=len(audio), hotwords=hotwords)
        return " 回退成功 "

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    monkeypatch.setattr(live, "transcribe_chunk", fake_transcribe)
    settings = type("S", (), {"whisper_model": "tiny-test", "voice_model": "", "whisper_hotwords": "Go"})()

    text = voice_input.transcribe_audio(np.full(1600, 0.1, dtype=np.float32), settings, sample_rate=16000)

    assert text == "回退成功"
    assert seen == {"size": 1600, "hotwords": "Go"}
    voice_input._MODEL_CACHE.clear()


def test_worker_exception_is_swallowed_and_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_audio, _settings, **_kwargs):
        raise RuntimeError("worker down")

    seen: list[str] = []

    def fake_load(_settings):
        seen.append("in-process")
        return "m"

    def fake_transcribe(_model, audio, sample_rate, hotwords):
        return " 进程内 "

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    monkeypatch.setattr(live, "transcribe_chunk", fake_transcribe)
    monkeypatch.setattr(asr_worker, "transcribe_short_via_worker", boom)
    settings = type("S", (), {"whisper_model": "tiny-test", "voice_model": "", "whisper_hotwords": "Go"})()

    text = voice_input.transcribe_wav(_wav_bytes(np.full(1600, 0.2, dtype=np.float32)), settings)

    assert text == "进程内"
    assert seen == ["in-process"]
    voice_input._MODEL_CACHE.clear()


def test_warm_model_uses_worker_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    warmed: list[str] = []

    def fake_warmup(_settings, *, model: str = "", timeout: float = 60.0) -> bool:
        warmed.append(model)
        return True

    monkeypatch.setattr(asr_worker, "warmup_worker", fake_warmup)
    settings = type("S", (), {"whisper_model": "tiny-test", "voice_model": "small-test"})()

    assert voice_input.warm_model(settings) is True
    assert warmed == ["small-test"]


def test_warm_model_falls_back_in_process_when_worker_down(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[str] = []

    def fake_load(_settings):
        loaded.append("in-process")
        return "m"

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    settings = type("S", (), {"whisper_model": "tiny-test", "voice_model": "", "whisper_hotwords": "Go"})()

    # conftest patches ensure_worker to "", so warmup_worker returns False.
    assert voice_input.warm_model(settings) is True
    assert loaded == ["in-process"]
    voice_input._MODEL_CACHE.clear()


# -- priority: final question preempts queued/running preview ---------------


def test_final_short_job_cancels_preview_and_runs_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    entered = threading.Event()

    class _BlockingModel(_FakeModel):
        def transcribe(self, audio: np.ndarray, **kwargs):
            entered.set()
            release.wait(timeout=3.0)
            return [type("Seg", (), {"text": "预览"})()], None

    model = _BlockingModel()
    _patch_model(monkeypatch, model)
    worker = ASRWorker(_settings(tmp_path))
    audio = np.full(1600, 0.1, dtype=np.float32)
    encoded = base64.b64encode(audio.tobytes()).decode("ascii")

    def payload(priority: str) -> dict:
        return {
            "audio_format": "pcm_f32",
            "audio": encoded,
            "sample_rate": 16000,
            "language": "zh",
            "hotwords": "",
            "priority": priority,
        }

    # First preview starts decoding and blocks inside the model.
    first_preview = worker.start_short_job(payload("preview"))
    assert entered.wait(timeout=2.0)
    # A second preview queues behind it, then the final question arrives.
    queued_preview = worker.start_short_job(payload("preview"))
    final = worker.start_short_job(payload("final"))
    assert worker._job(queued_preview["job_id"])["status"] == "cancelled"

    # Release the blocking preview: its abort event makes it cancel at the
    # segment boundary, and the final job is next (ahead of the cancelled one).
    release.set()
    deadline = time.time() + 3.0
    while time.time() < deadline:
        job = worker._job(final["job_id"])
        if job and job.get("status") in {"done", "error"}:
            break
        time.sleep(0.02)
    assert worker._job(final["job_id"])["status"] == "done"
    assert worker._job(first_preview["job_id"])["status"] == "cancelled"
