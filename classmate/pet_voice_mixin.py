"""Microphone capture and short-question transcription for the pet controller.

This is a plain mixin (not a ``QObject``): it owns the recorder lifecycle, the
best-effort preview decode and the final transcription worker. It never starts
a Qt object; timers and signals live on the controller.

Required host members (provided by ``PetController``)
------------------------------------------------------
State: ``settings, run, t, recorder, recording, voice_busy, voice_partial,
_preview_seq, _preview_running, _preview_lock, warmup``.

Helpers / signals: ``touch()``, ``_set_status()``, ``_apply_event()``,
``voiceChanged``, ``voicePartial``, ``voiceWarmupChanged``, ``_voiceArrived``,
``ask()``.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from . import desktop_theme

LOGGER = logging.getLogger(__name__)

# Preview decode cadence: a partial transcription is a nicety, not the answer.
# Throttling keeps a slow machine from spending CPU decoding overlapping slices
# while the final transcription already owns the single decode channel.
_VOICE_PREVIEW_INTERVAL_S = 1.0
_VOICE_PREVIEW_DELAY_S = 1.2
# If one preview decode takes longer than this, the machine is too slow for
# preview to be free: disable preview for the rest of the session so the final
# question never queues behind a long partial decode.
_VOICE_PREVIEW_SLOW_S = 1.2
_PREVIEW_SAMPLE_RATE = 16000
# Only the most recent few seconds: a shorter slice decodes faster, so a
# preview that is already running when the user stops delays the final by less.
_VOICE_PREVIEW_MAX_S = 3.0


class PetVoiceMixin:
    """Recording / preview / transcription behaviour for the pet controller."""

    # -- recording lifecycle ----------------------------------------------

    def toggle_voice(self) -> None:
        self.touch()
        if not self.run:
            self._set_status("还没有可用的课程笔记；先点「打开网页」导入一节课，再用语音问。")
            return
        if self.warmup.snapshot()["status"] == "failed":
            self.prewarm_voice()  # allow a retry after a prior failed warm-up
        if self.voice_busy:
            return
        if self.recorder is not None:
            self._voice_timer.stop()
            self._reset_voice_preview()
            recorder = self.recorder
            self.recorder = None
            self.recording = False
            self.voice_busy = True
            self.voiceChanged.emit()
            self._apply_event(["working"])
            self._set_status("小页正在把你说的转成文字…")
            run = dict(self.run)
            t = float(self.t)
            # Stop the recorder off the UI thread: on Windows WASAPI teardown
            # can take hundreds of ms, and blocking here made the chat panel
            # look frozen right after pressing stop.
            threading.Thread(
                target=self._voice_worker,
                args=(run, t, recorder, time.perf_counter()),
                name="classmate-pet-voice",
                daemon=True,
            ).start()
            return
        try:
            from .desktop_voice import MicRecorder

            recorder = MicRecorder()
            recorder.start()
        except Exception as exc:
            self.recorder = None
            self.recording = False
            self._apply_event(["error"])
            self._set_status(f"语音打不开：{type(exc).__name__}: {exc}")
            self.voiceChanged.emit()
            return
        self.recorder = recorder
        self.recording = True
        # Recording start: background-confirm the worker is alive and raise it
        # if it has idled out. This runs in the keepalive thread pool; the mic
        # recording never blocks on it.
        self.keepalive.ensure_alive()
        with self._preview_lock:
            self.voice_partial = ""
            self._preview_seq += 1
            self._preview_running = False
            self._preview_last_run = 0.0
        self._apply_event(["wait_user"])
        warmup = self.warmup.snapshot()
        hint = f"语音模型还在准备（{warmup['progress']}%），先录着，好了马上转写…"
        self._set_status(hint if warmup["status"] == "warming" else "正在听你说… 停顿一会儿会自动发送，也可以再点「停止」；没说完别停太久。")
        self.voiceChanged.emit()
        if callable(getattr(recorder, "should_auto_stop", None)):
            self._voice_timer.start()
        if self._preview_enabled():
            self._preview_timer.start()
        from PySide6.QtCore import QTimer

        QTimer.singleShot(700, self._voice_ready_check)

    def _preview_enabled(self) -> bool:
        if getattr(self, "_preview_slow", False):
            return False
        return bool(getattr(self.settings, "voice_preview_enabled", False))

    def _reset_voice_preview(self) -> None:
        """Stop preview ticks, invalidate in-flight snapshots and clear text."""
        self._preview_timer.stop()
        with self._preview_lock:
            self._preview_seq += 1
            self._preview_running = False
            self.voice_partial = ""
            self._preview_last_run = 0.0

    def _poll_voice_preview(self) -> None:
        recorder = self.recorder
        if recorder is None or not self.recording or self.voice_busy:
            return
        if not self._preview_enabled():
            if getattr(self, "_preview_slow", False):
                self._preview_timer.stop()
            return
        elapsed = float(getattr(recorder, "elapsed", 0.0) or 0.0)
        speech = bool(getattr(recorder, "speech_started", False))
        if elapsed < _VOICE_PREVIEW_DELAY_S or not speech:
            return
        # Throttle overlapping preview decodes; a single-slot worker already
        # prevents backlog, but the interval keeps a slow machine idle between
        # slices instead of decoding one after another.
        now = time.monotonic()
        with self._preview_lock:
            if self._preview_running or now - self._preview_last_run < _VOICE_PREVIEW_INTERVAL_S:
                return
            snapshot = getattr(recorder, "snapshot", None)
            if not callable(snapshot):
                return
            try:
                audio = snapshot()
            except Exception:
                return
            if getattr(audio, "size", 0) == 0:
                return
            audio = audio[-int(_PREVIEW_SAMPLE_RATE * _VOICE_PREVIEW_MAX_S):]
            self._preview_seq += 1
            self._preview_running = True
            self._preview_last_run = now
            seq = self._preview_seq
        threading.Thread(
            target=self._preview_worker,
            args=(audio, seq),
            name="classmate-pet-voice-preview",
            daemon=True,
        ).start()

    def _preview_worker(self, audio: Any, seq: int) -> None:
        text = ""
        started = time.monotonic()
        slow = False
        try:
            from .voice_input import transcribe_preview

            text = transcribe_preview(audio, self.settings) or ""
        except Exception:
            text = ""
        if time.monotonic() - started > _VOICE_PREVIEW_SLOW_S:
            slow = True
        # Validate the sequence and publish the partial under the preview
        # lock; the slow decode already ran outside it. A stale result (reset
        # or recording ended) must not write back the old text or emit.
        with self._preview_lock:
            stale = seq != self._preview_seq or not self.recording
            self._preview_running = False
            if slow:
                self._preview_slow = True
            if stale:
                return
            self.voice_partial = text.strip()
            partial = self.voice_partial
        self.voicePartial.emit(partial)

    def _poll_voice(self) -> None:
        if self.recorder is None or not self.recording:
            self._voice_timer.stop()
            return
        checker = getattr(self.recorder, "should_auto_stop", None)
        if callable(checker) and checker():
            self._voice_timer.stop()
            self._set_status("听你说完了，正在转文字…")
            self.toggle_voice()

    def _voice_ready_check(self) -> None:
        recorder = self.recorder
        if recorder is None:
            return
        if recorder.error and not recorder.busy():
            self._voice_timer.stop()
            self._reset_voice_preview()
            error = recorder.error
            self.recorder = None
            self.recording = False
            self._apply_event(["error"])
            self._set_status(f"没录上音：{error}")
            self.voiceChanged.emit()

    def _voice_worker(self, run: dict[str, Any], t: float, audio_or_recorder: Any, started_at: float = 0.0) -> None:
        started = started_at or time.perf_counter()
        stop_started = time.perf_counter()
        try:
            stopper = getattr(audio_or_recorder, "stop", None)
            if callable(stopper):
                audio, error = stopper()
                stop_s = round(time.perf_counter() - stop_started, 3)
                if error:
                    self._voiceArrived.emit(
                        {"ok": False, "stage": "stop", "run_id": run["run_id"], "error": str(error)}
                    )
                    return
                if getattr(audio, "size", 0) == 0:
                    self._voiceArrived.emit(
                        {"ok": True, "empty": True, "run_id": run["run_id"], "t": t, "text": ""}
                    )
                    return
            else:
                audio = audio_or_recorder
                stop_s = 0.0
            audio_seconds = round(float(getattr(audio, "size", 0) or 0) / _PREVIEW_SAMPLE_RATE, 3)
            asr_started = time.perf_counter()
            from .desktop_voice import transcribe_recording

            text = transcribe_recording(audio, self.settings)
            asr_s = round(time.perf_counter() - asr_started, 3)
            elapsed = round(time.perf_counter() - started, 3)
            worker_state = str(self.keepalive.snapshot().get("status") or "")
            timing = {
                "audio_seconds": audio_seconds,
                "stop_s": stop_s,
                "asr_s": asr_s,
                "elapsed_s": elapsed,
                "worker": worker_state,
            }
            self.last_voice_timing = timing
            LOGGER.info(
                "语音转写：音频 %.2fs，停麦 %.3fs，转写 %.3fs，点击→出字 %.3fs，worker=%s",
                audio_seconds, stop_s, asr_s, elapsed, worker_state,
            )
            self._voiceArrived.emit(
                {"ok": True, "run_id": run["run_id"], "t": t, "text": (text or "").strip(), "timing": timing}
            )
        except Exception as exc:
            self._voiceArrived.emit(
                {"ok": False, "run_id": run["run_id"], "error": f"{type(exc).__name__}: {exc}"}
            )

    def _on_voice_result(self, payload: dict[str, Any]) -> None:
        self._voice_timer.stop()
        self._reset_voice_preview()
        self.voice_busy = False
        self.recording = False
        self.recorder = None
        self.voiceChanged.emit()
        if not payload.get("ok"):
            self._apply_event(["error"])
            prefix = "没录上音" if payload.get("stage") == "stop" else "语音转文字失败"
            self._set_status(f"{prefix}：{payload.get('error') or '未知错误'}")
            return
        if payload.get("empty"):
            self._apply_event(["error"])
            self._set_status("没录到声音，再试一次。")
            return
        text = str(payload.get("text") or "").strip()
        if not text:
            self._apply_event(["error"])
            self._set_status("没听清，再说一次试试。")
            return
        if not self.run or str(payload.get("run_id") or "") != self.run.get("run_id"):
            self._apply_event(["error"])
            self._set_status(f"听到「{desktop_theme.brief(text, 30)}」，但已经换了一节课。")
            return
        self.t = float(payload.get("t") or self.t)
        self.ask(text, at_t=self.t)

    def cancel_voice(self) -> None:
        self._voice_timer.stop()
        self._reset_voice_preview()
        recorder = self.recorder
        self.recorder = None
        self.recording = False
        if recorder is not None:
            try:
                recorder.stop()
            except Exception:
                pass
