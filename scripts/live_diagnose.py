"""Diagnose live capture: measure what actually arrives, and save it for listening.

Guessing about "no speech detected" wastes turns. This records a fixed window
while a known file plays, reports the level of every block, writes the captured
audio to disk, and transcribes that saved file. Whichever stage is broken shows up
as a number instead of an opinion.
"""

from __future__ import annotations

import os
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.config import Settings
from classmate.live import SAMPLE_RATE, open_loopback, transcribe_chunk


def main() -> None:
    import winsound

    wav = Path(os.environ.get("TEMP", ".")) / "cm_lecture20.wav"
    if not wav.exists():
        print("missing", wav)
        return
    seconds = 12
    out = ROOT / "data" / "live_test" / "capture.wav"

    winsound.PlaySound(str(wav), winsound.SND_FILENAME | winsound.SND_ASYNC)
    blocks: list[np.ndarray] = []
    with open_loopback() as rec:
        while sum(len(b) for b in blocks) < SAMPLE_RATE * seconds:
            blocks.append(np.asarray(rec.record(numframes=SAMPLE_RATE // 2)).reshape(-1))
    winsound.PlaySound(None, winsound.SND_PURGE)

    audio = np.concatenate(blocks)
    levels = [float(np.sqrt(np.mean(b.astype(np.float64) ** 2))) for b in blocks]
    print(f"blocks={len(blocks)} total_seconds={len(audio)/SAMPLE_RATE:.1f}")
    print("rms min/avg/max:", f"{min(levels):.4f}", f"{sum(levels)/len(levels):.4f}", f"{max(levels):.4f}")
    print("peak:", float(np.abs(audio).max()))

    out.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(audio, -1, 1)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((pcm * 32767).astype(np.int16).tobytes())
    print("saved:", out, out.stat().st_size, "bytes")

    settings = Settings.from_env()
    from faster_whisper import WhisperModel

    model_dir = settings.data_dir / "models"
    local = model_dir / f"faster-whisper-{settings.whisper_model}"
    model = WhisperModel(str(local), device="cpu", compute_type="int8")
    text = transcribe_chunk(model, audio)
    print("transcript:", (text[:300] or "(空)"))


if __name__ == "__main__":
    main()
