"""Turn a recorded microphone question (WAV bytes) into text, locally.

The browser hands us whatever sample rate/channel count the OS recorded. Whisper
wants a single channel of float32 at 16 kHz, so decoding and resampling live in
one small pure function that is easy to test without a model or a microphone.
"""

from __future__ import annotations

import io
import wave
from typing import Any

import numpy as np

TARGET_RATE = 16000

# Loading whisper takes seconds; a process keeps the first successful model.
_MODEL_CACHE: dict[str, Any] = {}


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


def _load_model(settings: Any) -> Any:
    try:
        from .live import _load_asr_model
    except Exception as exc:  # pragma: no cover - depends on optional dependency
        raise RuntimeError(f"本机语音识别不可用：{type(exc).__name__}: {exc}") from exc
    model_name = str(getattr(settings, "whisper_model", "") or "default")
    model = _MODEL_CACHE.get(model_name)
    if model is None:
        model = _load_asr_model(settings)
        _MODEL_CACHE[model_name] = model
    return model


def _resample(audio: np.ndarray, rate: int, target_rate: int) -> np.ndarray:
    if rate == target_rate or audio.size == 0:
        return np.asarray(audio, dtype=np.float32)
    duration = audio.size / float(rate)
    out_size = max(1, int(round(duration * target_rate)))
    src_x = np.linspace(0.0, duration, num=audio.size, endpoint=False)
    dst_x = np.linspace(0.0, duration, num=out_size, endpoint=False)
    return np.interp(dst_x, src_x, audio).astype(np.float32)


def transcribe_audio(audio: Any, settings: Any, *, sample_rate: int = TARGET_RATE) -> str:
    """Transcribe mono microphone samples already in memory."""
    data = _resample(np.asarray(audio, dtype=np.float32).reshape(-1), int(sample_rate), TARGET_RATE)
    if data.size == 0:
        return ""
    model = _load_model(settings)
    from .live import transcribe_chunk

    hotwords = str(getattr(settings, "whisper_hotwords", "") or "")
    text = transcribe_chunk(model, data, sample_rate=TARGET_RATE, hotwords=hotwords)
    return " ".join(str(text).split())


def transcribe_wav(wav_bytes: bytes, settings: Any) -> str:
    """Transcribe one recorded question. Raises RuntimeError with a readable reason."""
    if not wav_bytes:
        return ""
    audio = wav_bytes_to_audio(wav_bytes)
    if audio.size == 0:
        return ""
    model = _load_model(settings)
    from .live import transcribe_chunk

    hotwords = str(getattr(settings, "whisper_hotwords", "") or "")
    text = transcribe_chunk(model, audio, sample_rate=TARGET_RATE, hotwords=hotwords)
    return " ".join(str(text).split())