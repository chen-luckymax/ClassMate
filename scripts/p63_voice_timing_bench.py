"""P6.3 voice timing before/after benchmark on a real WAV clip.

Measures the same local Whisper snapshot with the previous heavy decode
parameters vs the new greedy short-question parameters, plus a simulated
MicRecorder stream to measure silence auto-stop wait (1.15s vs 0.85s).
Writes ``before_after_benchmark`` into ``p63-voice-timing.json``.
"""

from __future__ import annotations

import json
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classmate.config import Settings  # noqa: E402
from classmate.utils import atomic_write_json  # noqa: E402

LATEST = ROOT / "artifacts" / "self-check" / "latest"
OUT = LATEST / "p63-voice-timing.json"
AUDIO = LATEST / "audio" / "clip_a.wav"


def _snapshot(settings):
    for snap in (settings.data_dir / "models").glob("models--*/snapshots/*"):
        if (snap / "model.bin").exists() and (snap / "config.json").exists():
            return snap
    return None


def _decode_bench() -> dict:
    from faster_whisper import WhisperModel

    settings = Settings()
    snap = _snapshot(settings)
    if snap is None or not AUDIO.is_file():
        return {"source": "skipped", "reason": "no local whisper snapshot or wav sample"}
    t0 = time.perf_counter()
    model = WhisperModel(str(snap), device="cpu", compute_type="int8")
    load_s = round(time.perf_counter() - t0, 3)
    cases = {
        "before_heavy": {
            "beam_size": 5,
            "best_of": 5,
            "without_timestamps": False,
            "condition_on_previous_text": True,
        },
        "after_greedy": {
            "beam_size": 1,
            "best_of": 1,
            "without_timestamps": True,
            "condition_on_previous_text": False,
        },
    }
    out = {
        "source": "real",
        "audio": str(AUDIO.relative_to(ROOT)),
        "audio_bytes": AUDIO.stat().st_size,
        "model": str(snap.name),
        "device": "cpu",
        "compute_type": "int8",
        "model_load_seconds": load_s,
        "note": "same wav, same warm model, one decode after another; first run includes warmup",
    }
    for name, opts in cases.items():
        t0 = time.perf_counter()
        segments, info = model.transcribe(
            str(AUDIO), vad_filter=True, language="zh", **opts
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
        elapsed = round(time.perf_counter() - t0, 3)
        out[name] = {
            "options": opts,
            "seconds": elapsed,
            "duration_s": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "text": text[:120],
        }
    before = out["before_heavy"]["seconds"]
    after = out["after_greedy"]["seconds"]
    out["speedup"] = round(before / after, 2) if after > 0 else None
    out["saved_seconds"] = round(before - after, 3)
    return out


def _stop_wait_bench() -> dict:
    from classmate.desktop_voice import MicRecorder
    import numpy as np

    class _FakeRecorder:
        def __init__(self, rate: int, frames: int):
            self.rate = rate
            self.frames = frames
            self.calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def record(self, numframes=None):
            self.calls += 1
            # 0.5s speech (loud), then silence forever.
            if self.calls <= 5:
                return np.full(self.frames, 0.2, dtype=np.float32)
            time.sleep(self.frames / float(self.rate))
            return np.zeros(self.frames, dtype=np.float32)

    class _FakeMic:
        def recorder(self, samplerate=16000, channels=1):
            return _FakeRecorder(samplerate, 800)  # 50ms per frame

    fake = types.ModuleType("soundcard")
    fake.default_microphone = lambda: _FakeMic()
    old = sys.modules.get("soundcard")
    sys.modules["soundcard"] = fake
    out = {"source": "simulated_stream", "framerate": 16000, "frame_seconds": 0.05}
    try:
        for label, silence in (("before", 1.15), ("after", 0.85)):
            rec = MicRecorder(silence_seconds=silence)
            rec.start()
            started = time.perf_counter()
            while not rec.should_auto_stop() and time.perf_counter() - started < 5:
                time.sleep(0.01)
            elapsed = round(time.perf_counter() - started, 3)
            rec.stop(timeout=1.0)
            # speech chunks are returned instantly; elapsed is dominated by silence wait.
            out[label] = {"silence_seconds": silence, "auto_stop_elapsed_s": elapsed}
        out["saved_seconds"] = round(
            out["before"]["auto_stop_elapsed_s"] - out["after"]["auto_stop_elapsed_s"], 3
        )
    finally:
        if old is None:
            sys.modules.pop("soundcard", None)
        else:
            sys.modules["soundcard"] = old
    return out


def main() -> int:
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {}
    data["before_after_benchmark"] = {
        "decode": _decode_bench(),
        "silence_auto_stop": _stop_wait_bench(),
    }
    # Pull real text-LLM question response timing from the tutor proof if present.
    tutor_file = LATEST / "p63-tutor-llm.json"
    if tutor_file.is_file():
        tutor = json.loads(tutor_file.read_text(encoding="utf-8"))
        cases = tutor.get("cases") or []
        if cases:
            data["before_after_benchmark"]["question_response"] = {
                "source": "real" if tutor.get("mode") == "real" else "mock",
                "seconds": cases[0].get("elapsed_s"),
                "note": "text LLM tutor explain stage (not full microphone end-to-end)",
                "model": tutor.get("model", ""),
                "mode": tutor.get("mode", ""),
            }
    data["baseline_note"] = (
        "Decode before/after measured on the same local wav with the same warm Whisper snapshot; "
        "silence auto-stop measured with a simulated microphone stream; real microphone capture, "
        "worker IPC and full voice->LLM end-to-end are not measured and remain labeled mock/skipped."
    )
    atomic_write_json(OUT, data)
    print(json.dumps(data["before_after_benchmark"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())