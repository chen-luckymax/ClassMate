"""Live capture: one terminal-error path, and one model-load path that reports all attempts."""

import json

import pytest

from classmate.config import Settings
from classmate.live import LiveState, _fail_state, _load_asr_model


def test_fail_state_writes_a_terminal_error(tmp_path):
    out = tmp_path / "live"
    out.mkdir()
    state = LiveState(started_at="2026-01-01T00:00:00")

    got = _fail_state(out, state, "缺少 soundcard")

    assert got is state
    assert state.status == "error"
    assert state.error == "缺少 soundcard"
    assert state.finished_at
    data = json.loads((out / "live_state.json").read_text(encoding="utf-8"))
    assert data["status"] == "error"
    assert data["error"] == "缺少 soundcard"


def test_load_asr_model_keeps_every_device_failure(monkeypatch):
    from classmate import scanner

    monkeypatch.setattr(scanner, "_add_nvidia_dll_dirs", lambda: None)
    monkeypatch.setattr(scanner, "_asr_candidates", lambda settings: [("cpu", "int8"), ("cuda", "float16")])

    def boom(settings, device, compute_type):
        raise RuntimeError(f"no {device}")

    monkeypatch.setattr(scanner, "_load_whisper_model", boom)

    with pytest.raises(RuntimeError) as info:
        _load_asr_model(Settings())

    assert "cpu/int8" in str(info.value)
    assert "cuda/float16" in str(info.value)


def test_load_asr_model_returns_the_first_device_that_works(monkeypatch):
    from classmate import scanner

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(scanner, "_add_nvidia_dll_dirs", lambda: None)
    monkeypatch.setattr(scanner, "_asr_candidates", lambda settings: [("cpu", "int8"), ("cuda", "float16")])

    def fake(settings, device, compute_type):
        calls.append((device, compute_type))
        if device == "cuda":
            raise RuntimeError("no cuda")
        return "MODEL"

    monkeypatch.setattr(scanner, "_load_whisper_model", fake)

    assert _load_asr_model(Settings()) == "MODEL"
    assert calls == [("cpu", "int8")]
