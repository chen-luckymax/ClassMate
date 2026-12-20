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
    import gc

    gc.collect()  # 主线程里清掉残留 Tk 图片，避免后台线程触发 Tcl 析构卡死
    recorder = MicRecorder(frames_per_read=160)
    recorder.start()
    # 等采集线程真正收尾，而不是靠轮询 error 猜它跑完了。
    if not recorder._done.wait(5.0):
        import traceback

        frame = sys._current_frames().get(getattr(recorder._thread, "ident", None))
        stack = "".join(traceback.format_stack(frame)) if frame is not None else "no frame"
        raise AssertionError(
            f"麦克风线程 5 秒未结束 alive={recorder._thread.is_alive()} "
            f"error={recorder.error!r} chunks={len(recorder._chunks)} stack={stack}"
        )
    audio, error = recorder.stop()
    assert audio.size == 0, f"audio.size={audio.size} error={error!r}"
    assert "没有麦克风设备" in error, f"error={error!r} thread_alive={recorder._thread.is_alive()}"


def test_snapshot_matches_stop_audio(monkeypatch):
    fake = types.SimpleNamespace(default_microphone=lambda: _FakeMic())
    monkeypatch.setitem(sys.modules, "soundcard", fake)
    recorder = MicRecorder(frames_per_read=160)
    recorder.start()
    deadline = time.time() + 1.0
    while recorder.snapshot().size == 0 and time.time() < deadline:
        time.sleep(0.01)
    snapshot = recorder.snapshot()
    assert snapshot.size > 0
    audio, error = recorder.stop()
    assert error == ""
    # The recorder keeps appending until stop(); the snapshot must be a stable
    # prefix of the final audio, not mutated by later chunks.
    assert audio.size >= snapshot.size
    np.testing.assert_array_equal(audio[: snapshot.size], snapshot)


def test_snapshot_is_isolated_from_later_appends():
    recorder = MicRecorder(frames_per_read=160)
    first = np.full(1600, 0.25, dtype=np.float32)
    with recorder._chunks_lock:
        recorder._chunks.append(first)
    snapshot = recorder.snapshot()
    with recorder._chunks_lock:
        recorder._chunks.append(np.full(1600, 0.5, dtype=np.float32))
    # The snapshot keeps its own copy; later appends cannot change it.
    assert snapshot.size == 1600
    np.testing.assert_array_equal(snapshot, first)


def test_snapshot_empty_is_zero_float32():
    recorder = MicRecorder()
    snapshot = recorder.snapshot()
    assert snapshot.size == 0
    assert snapshot.dtype == np.float32