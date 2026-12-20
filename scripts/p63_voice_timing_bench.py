"""P6.3 voice timing before/after benchmark on a real WAV clip.

Measures the same local Whisper snapshot with the previous heavy decode
parameters vs the new greedy short-question parameters, plus a simulated
MicRecorder stream to measure silence auto-stop wait (1.15s vs 0.85s).
Writes ``before_after_benchmark`` into ``p63-voice-timing.json``.
"""

from __future__ import annotations

import base64
import json
import subprocess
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
# Isolated worker port for the exit/recovery check; the production desktop
# worker on 8766 and any running pet process are never touched.
WORKER_BENCH_PORT = 8798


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


def _short_payload(wav_bytes: bytes, settings: Settings) -> dict:
    return {
        "audio_format": "wav",
        "audio": base64.b64encode(wav_bytes).decode("ascii"),
        "language": "zh",
        "hotwords": settings.whisper_hotwords,
        "model": settings.whisper_model,
    }


def _wait_short_job(settings: Settings, job_id: str, timeout: float = 60.0) -> dict:
    from classmate import asr_worker

    deadline = time.time() + timeout
    while time.time() < deadline:
        job = asr_worker._json_request(settings, "GET", f"/jobs/{job_id}", timeout=5.0)
        if job and job.get("status") in {"done", "error", "cancelled"}:
            return job
        time.sleep(0.05)
    return {"status": "error", "text": "", "error": "client poll timeout"}


def _worker_recovery_bench() -> dict:
    """Boot an isolated worker, transcribe hot twice, exit it, then recover.

    Mirrors the desktop keepalive/录音前恢复 path: after the worker idles out,
    ``ensure_worker`` respawns the child and ``warmup_worker`` reloads the model.
    Port and process are isolated; the 8766 production worker and the pet app
    are never touched.
    """
    import os

    from classmate import asr_worker

    if not AUDIO.is_file():
        return {"source": "skipped", "reason": "缺少 clip_a.wav 样本"}
    settings = Settings.from_env(
        overrides={"data_dir": ROOT / "data", "asr_worker_port": WORKER_BENCH_PORT}
    )
    log_path = LATEST / "voice-recovery-worker.log"
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc: subprocess.Popen | None = None
    wav = AUDIO.read_bytes()

    def transcribe_once() -> dict:
        started = time.perf_counter()
        posted = asr_worker._json_request(
            settings, "POST", "/transcribe_short", _short_payload(wav, settings), timeout=10.0
        )
        if not posted or not posted.get("job_id"):
            return {"status": "error", "text": "", "error": "worker rejected job"}
        job = _wait_short_job(settings, str(posted["job_id"]))
        return {
            "status": job.get("status"),
            "text": str(job.get("text") or ""),
            "seconds": job.get("seconds"),
            "queued_s": job.get("queued_s"),
            "duration_s": round(time.perf_counter() - started, 3),
        }

    try:
        with log_path.open("ab") as log:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "classmate.asr_worker",
                    "--port",
                    str(WORKER_BENCH_PORT),
                    "--idle-timeout",
                    "120",
                ],
                cwd=str(ROOT),
                env=os.environ.copy(),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        health = None
        deadline = time.time() + 30.0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            health = asr_worker.health(settings, timeout=1.0)
            if health is not None:
                break
            time.sleep(0.4)
        if health is None:
            return {"source": "error", "port": WORKER_BENCH_PORT, "reason": "隔离端口 worker 未起来"}

        # Cold model load through /warmup.
        t0 = time.perf_counter()
        warm = asr_worker._json_request(
            settings, "POST", "/warmup", {"model": settings.whisper_model}, timeout=120.0
        )
        cold_s = round(time.perf_counter() - t0, 3)
        hot = [transcribe_once(), transcribe_once()]

        # Simulate the 30-minute idle exit: shut the worker down and confirm it is gone.
        asr_worker._json_request(settings, "POST", "/shutdown", {}, timeout=5.0)
        try:
            proc.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            proc.kill()
        exited = asr_worker.health(settings, timeout=1.0) is None

        # Keepalive/录音前恢复: respawn then reload the model.
        t0 = time.perf_counter()
        asr_worker.ensure_worker(settings)
        recovered_warm = asr_worker.warmup_worker(
            settings, model=settings.whisper_model, timeout=120.0
        )
        reheat_s = round(time.perf_counter() - t0, 3)
        after = transcribe_once()

        # Shut the recovered worker down too; ensure_worker's respawned child
        # is not tracked as a Popen, so the HTTP shutdown is the cleanup path.
        asr_worker._json_request(settings, "POST", "/shutdown", {}, timeout=5.0)

        return {
            "source": "real",
            "port": WORKER_BENCH_PORT,
            "model": settings.whisper_model,
            "cold_warmup_s": cold_s,
            "warmup_ok": bool(warm and warm.get("ok")),
            "hot_repeat": hot,
            "worker_exited": exited,
            "reheat_recovery_s": reheat_s,
            "reheat_warmup_ok": bool(recovered_warm),
            "after_reheat": after,
            "note": "worker 复用项目 data 模型缓存只读快照；端口隔离，未触碰 8766 与桌宠进程。",
        }
    except Exception as exc:
        return {"source": "error", "port": WORKER_BENCH_PORT, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass


def main() -> int:
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {}
    data["before_after_benchmark"] = {
        "decode": _decode_bench(),
        "silence_auto_stop": _stop_wait_bench(),
        "worker_recovery": _worker_recovery_bench(),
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