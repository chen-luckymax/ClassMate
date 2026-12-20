"""Turn a recorded microphone question (WAV bytes) into text, locally.

The browser hands us whatever sample rate/channel count the OS recorded. Whisper
wants a single channel of float32 at 16 kHz, so decoding and resampling live in
one small pure function that is easy to test without a model or a microphone.
"""

from __future__ import annotations

import io
import threading
import wave
from typing import Any

import numpy as np

TARGET_RATE = 16000

# Loading whisper takes seconds; a process keeps the first successful model.
_MODEL_CACHE: dict[str, Any] = {}
_MODEL_LOCK = threading.Lock()
# Serialize every decode against the cached model: faster-whisper is not
# documented thread-safe, and the recording preview must never enter the same
# model concurrently with the final transcription. This lock never nests with
# ``_MODEL_LOCK`` (model load finishes before the decode lock is taken).
_DECODE_LOCK = threading.Lock()


def wav_bytes_to_audio(wav_bytes: bytes, target_rate: int = TARGET_RATE) -> np.ndarray:
    """Decode PCM WAV bytes into mono float32 in [-1, 1] at ``target_rate``."""
    if not wav_bytes:
        return np.zeros(0, dtype=np.float32)
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    if channels < 1 or width not in {1, 2, 4} or rate <= 0:
        raise ValueError(f"不支持的录音格式：{channels} 声道 / {width * 8} 位 / {rate} Hz")
    if width == 2:
        data = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        data = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if rate != target_rate and data.size > 0:
        data = _resample(data, rate, target_rate)
    return np.asarray(data, dtype=np.float32)


def _model_name(settings: Any) -> str:
    return str(getattr(settings, "voice_model", "") or getattr(settings, "whisper_model", "") or "default")


def _load_model(settings: Any) -> Any:
    try:
        from .live import _load_asr_model
    except Exception as exc:  # pragma: no cover - depends on optional dependency
        raise RuntimeError(f"本机语音识别不可用：{type(exc).__name__}: {exc}") from exc
    model_name = _model_name(settings)
    model = _MODEL_CACHE.get(model_name)
    if model is not None:
        return model
    with _MODEL_LOCK:
        model = _MODEL_CACHE.get(model_name)
        if model is not None:
            return model
        whisper_model = str(getattr(settings, "whisper_model", "") or "")
        load_settings = settings
        if model_name != whisper_model:
            # ``voice_model`` lets short desktop questions use a smaller local
            # model while lecture transcription keeps settings.whisper_model.
            try:
                from dataclasses import replace

                load_settings = replace(settings, whisper_model=model_name)
            except Exception:
                load_settings = settings
        try:
            model = _load_asr_model(load_settings)
        except Exception as small_exc:
            # The small model failed to load; fall back to the configured
            # whisper_model once and cache that under its own key.
            if model_name != whisper_model and whisper_model:
                try:
                    model = _load_asr_model(settings)
                except Exception as main_exc:
                    raise RuntimeError(
                        f"本机语音识别不可用：{type(main_exc).__name__}: {main_exc}"
                        f"（小模型：{type(small_exc).__name__}: {small_exc}）"
                    ) from main_exc
                _MODEL_CACHE[whisper_model] = model
                # Also cache under the voice_model key so the next lookup does
                # not retry the failing small model before hitting the fallback.
                _MODEL_CACHE[model_name] = model
                return model
            raise
        _MODEL_CACHE[model_name] = model
    return model


def _worker_transcribe(
    audio: Any,
    settings: Any,
    *,
    sample_rate: int,
    hotwords: str,
    language: str | None,
    priority: str = "final",
) -> str | None:
    """Ask the persistent worker to transcribe; ``None`` means fall back in-process."""
    try:
        if not getattr(settings, "asr_worker_enabled", True):
            return None
        from . import asr_worker

        return asr_worker.transcribe_short_via_worker(
            audio,
            settings,
            sample_rate=int(sample_rate),
            hotwords=hotwords,
            language=language,
            model=_model_name(settings),
            priority=priority,
        )
    except Exception:
        return None


def _inprocess_transcribe(data: np.ndarray, settings: Any, *, hotwords: str) -> str:
    model = _load_model(settings)
    from .live import transcribe_chunk

    with _DECODE_LOCK:
        text = transcribe_chunk(model, data, sample_rate=TARGET_RATE, hotwords=hotwords)
    return " ".join(str(text).split())


def warm_model(settings: Any) -> bool:
    """Warm the voice model ahead of time; never raise into the caller.

    The persistent worker is the preferred warm path: its model stays loaded
    across CLI processes. If the worker is unavailable, load the in-process
    model so the first question still works without a second delay.
    """
    try:
        if getattr(settings, "asr_worker_enabled", True):
            from . import asr_worker

            if asr_worker.warmup_worker(settings, model=_model_name(settings)):
                return True
        _load_model(settings)
        return True
    except Exception:
        return False


def _resample(audio: np.ndarray, rate: int, target_rate: int) -> np.ndarray:
    if rate == target_rate or audio.size == 0:
        return np.asarray(audio, dtype=np.float32)
    duration = audio.size / float(rate)
    out_size = max(1, int(round(duration * target_rate)))
    src_x = np.linspace(0.0, duration, num=audio.size, endpoint=False)
    dst_x = np.linspace(0.0, duration, num=out_size, endpoint=False)
    return np.interp(dst_x, src_x, audio).astype(np.float32)


def trim_silence(
    audio: np.ndarray,
    *,
    sample_rate: int = TARGET_RATE,
    threshold: float = 0.012,
    pad_seconds: float = 0.08,
) -> np.ndarray:
    """Strip leading/trailing silence so Whisper only sees the spoken part.

    The mic recorder already auto-stops on silence; trimming the remaining
    head/tail saves a meaningful amount of CPU decode time on short questions.
    An all-silent clip is returned unchanged so callers keep their error path.
    """
    data = np.asarray(audio, dtype=np.float32).reshape(-1)
    if data.size == 0:
        return data
    frame = max(1, int(sample_rate * 0.02))
    usable = data[: (data.size // frame) * frame]
    if usable.size == 0:
        return data
    rms = np.sqrt(np.mean(usable.reshape(-1, frame) ** 2, axis=1))
    active = np.flatnonzero(rms >= threshold)
    if active.size == 0:
        return data
    pad = int(sample_rate * pad_seconds)
    start = max(0, int(active[0]) * frame - pad)
    end = min(data.size, (int(active[-1]) + 1) * frame + pad)
    return data[start:end]


def transcribe_audio(audio: Any, settings: Any, *, sample_rate: int = TARGET_RATE) -> str:
    """Transcribe mono microphone samples already in memory.

    The persistent worker is tried first; a worker miss falls back to the
    in-process model so ASR never depends on the child process being alive.
    """
    data = _resample(np.asarray(audio, dtype=np.float32).reshape(-1), int(sample_rate), TARGET_RATE)
    if data.size == 0:
        return ""
    data = trim_silence(data, sample_rate=TARGET_RATE)
    hotwords = str(getattr(settings, "whisper_hotwords", "") or "")
    text = _worker_transcribe(data, settings, sample_rate=TARGET_RATE, hotwords=hotwords, language=None)
    if text is not None:
        return " ".join(str(text).split())
    return _inprocess_transcribe(data, settings, hotwords=hotwords)


def transcribe_wav(wav_bytes: bytes, settings: Any) -> str:
    """Transcribe one recorded question. Raises RuntimeError with a readable reason."""
    if not wav_bytes:
        return ""
    audio = trim_silence(wav_bytes_to_audio(wav_bytes), sample_rate=TARGET_RATE)
    if audio.size == 0:
        return ""
    hotwords = str(getattr(settings, "whisper_hotwords", "") or "")
    text = _worker_transcribe(audio, settings, sample_rate=TARGET_RATE, hotwords=hotwords, language=None)
    if text is not None:
        return " ".join(str(text).split())
    return _inprocess_transcribe(audio, settings, hotwords=hotwords)


def transcribe_preview(
    audio: Any,
    settings: Any,
    *,
    sample_rate: int = TARGET_RATE,
    min_seconds: float = 0.3,
) -> str:
    """Best-effort partial text shown while recording; the final decode wins.

    Empty, too-short or all-silent clips return ``""`` without touching the
    model. Every failure is swallowed so a preview can never block or pop an
    error into the UI. The persistent worker is tried first; a miss falls back
    to the in-process model, keeping the small-model fallback and dual-cache
    behaviour intact.
    """
    try:
        data = _resample(
            np.asarray(audio, dtype=np.float32).reshape(-1), int(sample_rate), TARGET_RATE
        )
        if data.size == 0:
            return ""
        if data.size < int(TARGET_RATE * max(0.0, min_seconds)):
            return ""
        data = trim_silence(data, sample_rate=TARGET_RATE)
        if data.size == 0 or float(np.sqrt(np.mean(np.square(data)))) < 0.005:
            return ""
        hotwords = str(getattr(settings, "whisper_hotwords", "") or "")
        # Preview is always low priority: a final question preempts it in the
        # worker queue and cancels a queued preview before it starts decoding.
        text = _worker_transcribe(
            data, settings, sample_rate=TARGET_RATE, hotwords=hotwords,
            language=None, priority="preview",
        )
        if text is None:
            text = _inprocess_transcribe(data, settings, hotwords=hotwords)
        return " ".join(str(text).split())
    except Exception:
        return ""