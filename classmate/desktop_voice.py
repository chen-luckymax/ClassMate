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
    """Toggle recorder with energy-based silence auto-stop.

    ``start()`` opens the mic, ``stop()`` returns samples + error. When the
    learner finishes a sentence and stays quiet for ``silence_seconds`` after
    at least ``min_speech_seconds`` of speech, the recorder closes itself and
    sets ``auto_stop`` so the controller can transcribe immediately without
    another click.
    """

    def __init__(
        self,
        *,
        samplerate: int = SAMPLE_RATE,
        frames_per_read: int = 1600,
        silence_seconds: float = 0.85,
        min_speech_seconds: float = 0.28,
        max_seconds: float = 35.0,
        noise_floor: float = 0.010,
    ) -> None:
        self.samplerate = int(samplerate)
        self.frames_per_read = max(160, int(frames_per_read))
        self.silence_seconds = max(0.3, float(silence_seconds))
        self.min_speech_seconds = max(0.05, float(min_speech_seconds))
        self.max_seconds = max(2.0, float(max_seconds))
        self.noise_floor = max(0.001, float(noise_floor))
        self._chunks: list[np.ndarray] = []
        self._chunks_lock = threading.RLock()
        self._stop = threading.Event()
        self._auto_stop = threading.Event()
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self.error = ""
        self.speech_started = False
        self.level = 0.0
        self.elapsed = 0.0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._chunks_lock:
            self._chunks = []
        self.error = ""
        self._stop.clear()
        self._auto_stop.clear()
        self._done.clear()
        self.speech_started = False
        self.level = 0.0
        self.elapsed = 0.0
        self._thread = threading.Thread(target=self._run, name="classmate-mic", daemon=True)
        self._thread.start()

    def prewarm(self, settings: Any) -> None:
        """Load Whisper while the learner is speaking, not after they stop."""
        from .voice_input import warm_model

        threading.Thread(
            target=warm_model,
            args=(settings,),
            name="classmate-voice-warm",
            daemon=True,
        ).start()

    def should_auto_stop(self) -> bool:
        return self._auto_stop.is_set()

    def _run(self) -> None:
        speech_time = 0.0
        silence_time = 0.0
        try:
            import soundcard as sc

            mic = sc.default_microphone()
            if mic is None:
                raise RuntimeError("没有检测到麦克风")
            threshold = max(0.015, self.noise_floor * 2.4)
            with mic.recorder(samplerate=self.samplerate, channels=1) as recorder:
                while not self._stop.is_set():
                    chunk = recorder.record(numframes=self.frames_per_read)
                    data = np.asarray(chunk, dtype=np.float32).reshape(-1)
                    if data.size:
                        with self._chunks_lock:
                            self._chunks.append(data)
                    self.elapsed += data.size / float(self.samplerate)
                    rms = float(np.sqrt(np.mean(np.square(data)))) if data.size else 0.0
                    self.level = rms
                    if rms >= threshold:
                        if not self.speech_started:
                            self.speech_started = True
                        speech_time += data.size / float(self.samplerate)
                        silence_time = 0.0
                        if speech_time >= self.min_speech_seconds and self.elapsed >= self.max_seconds:
                            self._auto_stop.set()
                            break
                    elif self.speech_started:
                        silence_time += data.size / float(self.samplerate)
                        if silence_time >= self.silence_seconds:
                            self._auto_stop.set()
                            break
                    elif self.elapsed >= self.max_seconds:
                        # Nobody started speaking; stop so the UI does not hang.
                        self._auto_stop.set()
                        break
        except Exception as exc:  # missing device / driver / permission
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self._done.set()

    def snapshot(self) -> np.ndarray:
        """Thread-safe copy of the samples collected so far. Read-only for the
        recording preview; it never touches the auto-stop events."""
        with self._chunks_lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            return np.asarray(np.concatenate(self._chunks), dtype=np.float32)

    def busy(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive() and not self._stop.is_set())

    def stop(self, timeout: float = 2.0) -> tuple[np.ndarray, str]:
        self._stop.set()
        if self._thread is not None:
            self._done.wait(timeout=max(0.1, timeout))
            self._thread.join(timeout=0.1)
        with self._chunks_lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32), self.error
            audio = np.concatenate(self._chunks)
        return np.asarray(audio, dtype=np.float32), self.error


def transcribe_recording(audio: Any, settings: Any) -> str:
    from .voice_input import transcribe_audio

    return transcribe_audio(audio, settings, sample_rate=SAMPLE_RATE)