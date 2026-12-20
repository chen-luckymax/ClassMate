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


def test_warm_model_loads_once(monkeypatch):
    calls: list[object] = []

    def fake_load(settings):
        calls.append(settings)
        return "warm-model"

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    settings = type("S", (), {"whisper_model": "warm-test", "voice_model": "", "whisper_hotwords": "Go"})()
    assert voice_input.warm_model(settings) is True
    assert voice_input.warm_model(settings) is True
    assert len(calls) == 1
    voice_input._MODEL_CACHE.clear()


def test_fallback_to_whisper_model_when_small_fails(monkeypatch):
    from dataclasses import dataclass

    @dataclass
    class FakeSettings:
        whisper_model: str
        voice_model: str
        whisper_hotwords: str

    loaded: list[str] = []

    def fake_load(settings):
        loaded.append(settings.whisper_model)
        if settings.whisper_model == "small-test":
            raise RuntimeError("small model missing")
        return "main-model"

    def fake_transcribe(model, audio, sample_rate, hotwords):
        return " 回退成功 "

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    monkeypatch.setattr(live, "transcribe_chunk", fake_transcribe)
    settings = FakeSettings(whisper_model="tiny-test", voice_model="small-test", whisper_hotwords="Go")
    wav = _wav_bytes(np.zeros(1600, dtype=np.float32), 16000)
    assert voice_input.transcribe_wav(wav, settings) == "回退成功"
    assert loaded == ["small-test", "tiny-test"]
    assert voice_input._MODEL_CACHE["tiny-test"] == "main-model"
    # The fallback model is dual-cached under the voice_model key too, so the
    # next lookup hits the cache instead of retrying the failing small model.
    assert voice_input._MODEL_CACHE["small-test"] == "main-model"
    assert voice_input.transcribe_wav(wav, settings) == "回退成功"
    assert len(loaded) == 2
    voice_input._MODEL_CACHE.clear()


def test_both_load_failures_raise(monkeypatch):
    def fake_load(_settings):
        raise RuntimeError("boom")

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    settings = type(
        "S", (), {"whisper_model": "tiny-test", "voice_model": "small-test", "whisper_hotwords": "Go"}
    )()
    wav = _wav_bytes(np.zeros(1600, dtype=np.float32), 16000)
    with pytest.raises(RuntimeError):
        voice_input.transcribe_wav(wav, settings)
    voice_input._MODEL_CACHE.clear()


# -- recording preview -----------------------------------------------------


def _preview_settings():
    return type("S", (), {"whisper_model": "tiny-test", "voice_model": "", "whisper_hotwords": "Go"})()


def test_preview_folds_text_and_passes_hotwords(monkeypatch):
    seen = {}

    def fake_load(_settings):
        return "preview-model"

    def fake_transcribe(model, audio, sample_rate, hotwords):
        seen.update(model=model, size=len(audio), hotwords=hotwords)
        return "  这里  没懂 "

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    monkeypatch.setattr(live, "transcribe_chunk", fake_transcribe)
    samples = np.full(16000, 0.1, dtype=np.float32)  # 16k, above the short clip cutoff
    assert voice_input.transcribe_preview(samples, _preview_settings()) == "这里 没懂"
    assert seen == {"model": "preview-model", "size": 16000, "hotwords": "Go"}
    voice_input._MODEL_CACHE.clear()


def test_preview_empty_short_silent_skips_model(monkeypatch):
    calls: list[object] = []

    def fake_load(_settings):
        calls.append(_settings)
        return "never-used"

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    settings = _preview_settings()

    assert voice_input.transcribe_preview(np.zeros(0, dtype=np.float32), settings) == ""
    # 0.1 s clip, below min_seconds.
    short = np.full(160, 0.1, dtype=np.float32)
    assert voice_input.transcribe_preview(short, settings) == ""
    # All-silent clip: RMS below the preview floor.
    silent = np.zeros(16000, dtype=np.float32)
    assert voice_input.transcribe_preview(silent, settings) == ""
    assert calls == []
    voice_input._MODEL_CACHE.clear()


def test_preview_decode_exception_returns_empty(monkeypatch):
    def fake_load(_settings):
        return "preview-model"

    def fake_transcribe(_model, _audio, sample_rate, hotwords):
        raise RuntimeError("decode boom")

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    monkeypatch.setattr(live, "transcribe_chunk", fake_transcribe)
    samples = np.full(16000, 0.1, dtype=np.float32)
    assert voice_input.transcribe_preview(samples, _preview_settings()) == ""
    voice_input._MODEL_CACHE.clear()


def test_preview_reuses_cache_without_reloading(monkeypatch):
    loads: list[str] = []

    def fake_load(settings):
        loads.append(settings.whisper_model)
        return "cached-model"

    def fake_transcribe(_model, audio, sample_rate, hotwords):
        return "cached 文字"

    voice_input._MODEL_CACHE.clear()
    monkeypatch.setattr(live, "_load_asr_model", fake_load)
    monkeypatch.setattr(live, "transcribe_chunk", fake_transcribe)
    samples = np.full(16000, 0.1, dtype=np.float32)
    first = voice_input.transcribe_preview(samples, _preview_settings())
    second = voice_input.transcribe_preview(samples, _preview_settings())
    assert first == second == "cached 文字"
    assert len(loads) == 1
    voice_input._MODEL_CACHE.clear()