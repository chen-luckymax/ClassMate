import io
import wave

import numpy as np
import pytest

from classmate import live, voice_input
from classmate.voice_input import TARGET_RATE, transcribe_audio, wav_bytes_to_audio


def _wav_bytes(samples: np.ndarray, rate: int, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.astype("<i2").tobytes())
    return buffer.getvalue()


def test_decodes_mono_16k():
    samples = np.array([0, 16384, -16384, 32767], dtype="<i2")
    audio = wav_bytes_to_audio(_wav_bytes(samples, TARGET_RATE))
    assert audio.dtype == np.float32
    assert audio.shape == (4,)
    assert audio[1] == pytest.approx(0.5, abs=1e-3)
    assert audio[2] == pytest.approx(-0.5, abs=1e-3)


def test_mixes_stereo_and_resamples_8k_to_16k():
    stereo = np.zeros((800, 2), dtype="<i2")
    stereo[:, 0] = 1000
    stereo[:, 1] = 3000
    audio = wav_bytes_to_audio(_wav_bytes(stereo.reshape(-1), 8000, channels=2))
    assert audio.shape == (1600,)
    assert float(np.mean(np.abs(audio))) > 0.0


def test_empty_bytes_is_empty_audio():
    assert wav_bytes_to_audio(b"").shape == (0,)


def test_rejects_non_wav_bytes():
    with pytest.raises(Exception):
        wav_bytes_to_audio(b"not a wav")


def test_transcribe_audio_resamples_and_reuses_model(monkeypatch):
    seen = {}

    def fake_load(_settings):
        return "fake-model"

    def fake_transcribe(model, audio, sample_rate, hotwords):
        seen.update(model=model, rate=sample_rate, size=len(audio), hotwords=hotwords)
        return "  这里  没懂 "

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    monkeypatch.setattr(live, "transcribe_chunk", fake_transcribe)
    settings = type("S", (), {"whisper_model": "tiny-test", "whisper_hotwords": "Go"})()
    samples = np.zeros(800, dtype=np.float32)  # 8k, should become 1600 @ 16k
    assert transcribe_audio(samples, settings, sample_rate=8000) == "这里 没懂"
    assert seen == {"model": "fake-model", "rate": 16000, "size": 1600, "hotwords": "Go"}
    assert transcribe_audio(np.zeros(4, dtype=np.float32), settings) == "这里 没懂"
    voice_input._MODEL_CACHE.clear()