"""Microphone capture for the desktop companion.

The browser uses Streamlit's audio widget; Tk has no recorder. ``soundcard`` is
already a dependency for system-audio capture, and its default microphone
recorder gives us 16 kHz mono float32 frames. Recording and transcription stay
in memory and on this machine, matching the web path.
"""

from __future__ import annotations

import threading
from typing import Any

import numpy as np

SAMPLE_RATE = 16000


class MicRecorder:
    """Toggle recorder: start() opens the mic, stop() returns samples + error."""

    def __init__(self, *, samplerate: int = SAMPLE_RATE, frames_per_read: int = 1600) -> None:
        self.samplerate = int(samplerate)
        self.frames_per_read = max(160, int(frames_per_read))
        self._chunks: list[np.ndarray] = []
        self._stop = threading.Event()
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self.error = ""

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._chunks = []
        self.error = ""
        self._stop.clear()
        self._done.clear()
        self._thread = threading.Thread(target=self._run, name="classmate-mic", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            import soundcard as sc

            mic = sc.default_microphone()
            if mic is None:
                raise RuntimeError("没有检测到麦克风")
            with mic.recorder(samplerate=self.samplerate, channels=1) as recorder:
                while not self._stop.is_set():
                    chunk = recorder.record(numframes=self.frames_per_read)
                    data = np.asarray(chunk, dtype=np.float32).reshape(-1)
                    if data.size:
                        self._chunks.append(data)
        except Exception as exc:  # missing device / driver / permission
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self._done.set()

    def busy(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive() and not self._stop.is_set())

    def stop(self, timeout: float = 2.0) -> tuple[np.ndarray, str]:
        self._stop.set()
        if self._thread is not None:
            self._done.wait(timeout=max(0.1, timeout))
            self._thread.join(timeout=0.1)
        if not self._chunks:
            return np.zeros(0, dtype=np.float32), self.error
        audio = np.concatenate(self._chunks)
        return np.asarray(audio, dtype=np.float32), self.error


def transcribe_recording(audio: Any, settings: Any) -> str:
    from .voice_input import transcribe_audio

    return transcribe_audio(audio, settings, sample_rate=SAMPLE_RATE)