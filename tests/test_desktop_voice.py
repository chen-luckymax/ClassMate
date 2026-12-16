import sys
import time
import types

import numpy as np

from classmate.desktop_voice import MicRecorder


class _FakeRecorder:
    def __init__(self):
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def record(self, numframes: int):
        self.calls += 1
        time.sleep(0.003)
        return np.full((numframes, 1), 0.25, dtype=np.float32)


class _FakeMic:
    def recorder(self, **kwargs):
        assert kwargs["samplerate"] == 16000
        assert kwargs["channels"] == 1
        return _FakeRecorder()


def test_mic_recorder_collects_samples_until_stopped(monkeypatch):
    fake = types.SimpleNamespace(default_microphone=lambda: _FakeMic())
    monkeypatch.setitem(sys.modules, "soundcard", fake)
    recorder = MicRecorder(frames_per_read=160)
    recorder.start()
    deadline = time.time() + 1.0
    while not recorder._chunks and time.time() < deadline:
        time.sleep(0.01)
    audio, error = recorder.stop()
    assert error == ""
    assert audio.dtype == np.float32
    assert audio.size > 0
    assert float(audio[0]) == 0.25
    assert len(audio) % 160 == 0


def test_mic_recorder_reports_missing_microphone(monkeypatch):
    def fail():
        raise RuntimeError("没有麦克风设备")

    monkeypatch.setitem(sys.modules, "soundcard", types.SimpleNamespace(default_microphone=fail))
    recorder = MicRecorder(frames_per_read=160)
    recorder.start()
    deadline = time.time() + 1.0
    while not recorder.error and time.time() < deadline:
        time.sleep(0.01)
    audio, error = recorder.stop()
    assert audio.size == 0
    assert "没有麦克风设备" in error