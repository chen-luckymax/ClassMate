"""State and backend bridge for the PySide6 desktop pet.

The UI layer (``pet_window``) only paints and collects input. This controller
owns course matching, playhead sync, tutor requests, microphone capture and
``desktop_state.json`` so the desktop pet never needs the old Tk window.
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from . import desktop_theme
from . import pet_affect
from .config import Settings
from .desktop_runs import (
    capture_foreground,
    load_runs,
    match_run,
    read_ui_t,
    read_watching,
    recent_run,
    write_desktop_state,
)
from .pet_auto_focus import AutoFocusTracker
from .pet_chat_html import persist_chat_image
from .pet_focus import FocusTimer
from .pet_focus_mixin import PetFocusMixin
from .pet_prefs import auto_focus_enabled
from .pet_voice_mixin import PetVoiceMixin
from .pet_state_table import (
    default_hold_ms,
    enter_state,
    make_flags,
    resolve_highest_priority_state,
    should_revert_to_idle,
    can_sleep,
)
from .utils import format_timestamp, read_json
from .voice_keepalive import VoiceKeepAlive
from .voice_warmup import WarmupTracker, run_load

LOGGER = logging.getLogger(__name__)

MAX_HISTORY_MESSAGES = 40

# Recording preview timer tick interval (ms). Preview decode cadence and slice
# limits live in :mod:`classmate.pet_voice_mixin`.
_VOICE_PREVIEW_MS = 800

QUICK_PROMPTS = {
    "这段没懂": "这一段我没太懂，请用大白话结合当前字幕和笔记讲清楚。",
    "举个例子": "请结合我刚才看到的内容，举一个生活化的例子帮助理解。",
    "总结一下": "请用三句话总结当前这一段的核心内容。",
    "考考我": "请根据当前这一段内容出一道小题考我，先不要公布答案。",
}


class PetController(PetVoiceMixin, PetFocusMixin, QObject):
    stateChanged = Signal(str)
    statusChanged = Signal(str)
    contextChanged = Signal()
    conversationChanged = Signal()
    voiceChanged = Signal()
    voicePartial = Signal(str)
    voiceWarmupChanged = Signal(dict)
    answerReady = Signal(dict)
    hotkeyPressed = Signal()
    focusChanged = Signal()
    focusFinished = Signal(str)
    dndChanged = Signal(bool)
    focusUiChanged = Signal()
    autoFocusChanged = Signal()
    _answerArrived = Signal(dict)
    _voiceArrived = Signal(dict)
    _webReady = Signal(bool, str)
    _focusOcrReady = Signal(str, str, object)
    _ingestArrived = Signal(dict)
    _warmupResult = Signal(bool, str)
    _keepaliveEvent = Signal(dict)
    _chatArrived = Signal(str, str, str, bool)
    _answerDeltaArrived = Signal(str, str)
    _chatDeltaArrived = Signal(str, str)
    def __init__(self, settings: Settings, *, hotkey_spec: str = "ctrl+alt+c") -> None:
        super().__init__()
        self.settings = settings
        self.hotkey_spec = hotkey_spec
        self.run: dict[str, Any] | None = None
        self.t = 0.0
        self._match_source = ""
        self._manual_run_id = ""
        self._foreground_matched = False
        self._live = False
        self._pending_job: dict[str, Any] | None = None
        self._auto_ingest_url = ""
        self._ingest_seen_url = ""
        self._ingest_prompt_url = ""
        self._ingest_dismissed_url = ""
        self._ingest_cooldown: dict[str, float] = {}
        self._auto_ingest_active: dict[str, Any] | None = None
        self._pending_ingest_run: dict[str, Any] | None = None
        self._run_url_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(120)
        self._voice_timer.timeout.connect(self._poll_voice)
        # Created on the controller thread; never instantiate a QTimer inside a
        # worker thread.
        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(_VOICE_PREVIEW_MS)
        self._preview_timer.timeout.connect(self._poll_voice_preview)
        self.snapshot: dict[str, Any] = {}
        self.busy = False
        self.last_answer = ""
        self.conversations: dict[str, list[dict[str, Any]]] = {}
        self.pet_state = "idle"
        self.status = "正在找正在看的课…"
        self.recorder: Any = None
        self.recording = False
        self.voice_busy = False
        self.voice_partial = ""
        self._preview_seq = 0
        self._preview_running = False
        self._preview_lock = threading.Lock()
        self._preview_last_run = 0.0
        self.warmup = WarmupTracker()
        self.last_voice_timing: dict[str, Any] = {}
        self.keepalive = VoiceKeepAlive(
            self.settings,
            on_event=lambda snap: self._keepaliveEvent.emit(snap),
        )
        self._warmup_lock = threading.Lock()
        self._warmup_timer = QTimer(self)
        self._warmup_timer.setInterval(200)
        self._warmup_timer.timeout.connect(self._tick_warmup)
        self._auto_focus = AutoFocusTracker(enabled=auto_focus_enabled(self.settings))
        self._auto_session_start_wall: float | None = None
        self.hotkey_error = ""
        self.ask_open = False
        self.own_hwnds: set[int] = set()
        self.geometry_provider: Any = None
        self.card_geometry_provider: Any = None
        self._last_activity = time.monotonic()
        self.focus = FocusTimer()
        self.dnd = False
        self._last_focus_text = ""
        self.last_feedback: dict[str, str] | None = None
        self.feedback_recorded = ""
        self._state_token = 0
        self.affect = pet_affect.default_affect()
        self.pending_focus: dict[str, Any] | None = None
        self.focus_flow: dict[str, Any] | None = None
        self._focus_generation = 0
        self.pending_action: dict[str, Any] | None = None
        self._opening_web = False
        self._answerArrived.connect(self._on_answer)
        self._voiceArrived.connect(self._on_voice_result)
        self._webReady.connect(self._on_web_ready)
        self._focusOcrReady.connect(self._on_focus_ocr)
        self._ingestArrived.connect(self._on_ingest_result)
        self._warmupResult.connect(self._on_warmup_result)
        self._keepaliveEvent.connect(self._on_keepalive_event)
        self._chatArrived.connect(self._on_chat_answer)
        self._answerDeltaArrived.connect(self._on_answer_delta)
        self._chatDeltaArrived.connect(self._on_chat_delta)
    def prewarm_voice(self) -> None:
        """Warm the local voice model at start; state/progress go via voiceWarmupChanged."""
        has_model = (Path(self.settings.data_dir) / "models").is_dir()
        with self._warmup_lock:
            started = self.warmup.begin(has_model=has_model)
            snapshot = self.warmup.snapshot()
        self.voiceWarmupChanged.emit(snapshot)
        if not started:
            return
        self._warmup_timer.start()
        threading.Thread(target=self._warmup_worker, name="classmate-voice-prewarm", daemon=True).start()
    def voice_warmup(self) -> dict[str, Any]:
        """Read-only warm-up snapshot for payloads and the card."""
        return self.warmup.snapshot()
    def _warmup_worker(self) -> None:
        from .voice_input import warm_model

        ok, reason = run_load(lambda: warm_model(self.settings))
        self._warmupResult.emit(ok, reason)
    def _tick_warmup(self) -> None:
        self.voiceWarmupChanged.emit(self.warmup.tick())
    def _on_warmup_result(self, ok: bool, reason: str) -> None:
        self._warmup_timer.stop()
        self.voiceWarmupChanged.emit(self.warmup.mark_ready() if ok else self.warmup.mark_failed(reason))
        # Keep the worker alive only after a successful warm-up; a failed warm-up
        # retries on the next voice press, which starts the keepalive again.
        if ok:
            self.keepalive.start()
    def _on_keepalive_event(self, snapshot: dict[str, Any]) -> None:
        """Map a keepalive probe result onto the warm-up tracker (UI thread)."""
        status = str(snapshot.get("status") or "")
        if status == "healthy":
            if not self.warmup.ready:
                self.warmup.mark_ready()
            self.voiceWarmupChanged.emit(self.warmup.snapshot())
        elif status == "failed":
            self.warmup.mark_failed(snapshot.get("last_reason") or "语音模型没准备好")
            self.voiceWarmupChanged.emit(self.warmup.snapshot())
        elif status in {"missing", "warming"}:
            with self._warmup_lock:
                self.warmup.begin(has_model=(Path(self.settings.data_dir) / "models").is_dir())
            self.voiceWarmupChanged.emit(self.warmup.snapshot())
    def stop_keepalive(self) -> None:
        """Stop the keepalive probe thread on app exit; never leak it."""
        try:
            self.keepalive.stop()
        except Exception:
            LOGGER.debug("keepalive stop failed", exc_info=True)

    # -- state / helpers ------------------------------------------------
    def _set_status(self, text: str) -> None:
        text = str(text or "")
        if text == self.status:
            return
        self.status = text
        self.statusChanged.emit(text)
    def _flags(self) -> dict[str, bool]:
        return make_flags(
            busy=self.busy,
            recording=self.recording,
            voice_busy=self.voice_busy,
            dnd=self.dnd,
            focus=self.focus.active(),
        )
    def _set_state(self, state: str, *, hold_ms: int = 0) -> None:
        decision = enter_state(self.pet_state, state, flags=self._flags())
        if not decision.accepted:
            LOGGER.debug("state transition rejected: %s → %s (%s)", self.pet_state, state, decision.reason)
            return
        self.pet_state = state
        self.stateChanged.emit(state)
        hold = hold_ms if hold_ms > 0 else default_hold_ms(state)
        if hold > 0:
            self._state_token += 1
            token = self._state_token
            QTimer.singleShot(hold, lambda value=state, tok=token: self._revert_state(value, tok))
    def _revert_state(self, state: str, token: int | None = None) -> None:
        if token is not None and token != self._state_token:
            return
        if self.pet_state != state:
            return
        if not should_revert_to_idle(state, self._flags()):
            return
        self._set_state("idle")
    def touch(self) -> None:
        self._last_activity = time.monotonic()
        if self.pet_state == "sleep":
            self._set_state("idle")
    def _maybe_rest(self) -> None:
        if not can_sleep(self.pet_state, self._flags()):
            return
        if time.monotonic() - self._last_activity >= 240:
            self._set_state("sleep")
    def _apply_event(self, events: list[str], *, hold_ms: int = 0) -> None:
        target = resolve_highest_priority_state(events, flags=self._flags())
        self._set_state(target, hold_ms=hold_ms)
    def _note_affect(self, fact: str) -> None:
        self.affect = pet_affect.update(self.affect, fact, now=time.monotonic())
    def _chat(self, run_id: str) -> list[dict[str, Any]]:
        return self.conversations.setdefault(run_id, [])
    def _append_chat(self, run_id: str, message: dict[str, Any]) -> None:
        history = self._chat(run_id)
        history.append(message)
        overflow = len(history) - MAX_HISTORY_MESSAGES
        if overflow > 0:
            del history[:overflow]
    def current_chat(self) -> list[dict[str, Any]]:
        if not self.run:
            return []
        return self._chat(str(self.run["run_id"]))
    def _read_watching(self) -> dict[str, Any] | None:
        """Last real-browser watching snapshot; ``None`` when unavailable."""
        try:
            return read_watching(self.settings)
        except Exception:
            return None

    # -- passive follow-along (auto focus) ---------------------------------

    @property
    def auto_focus_active(self) -> bool:
        """Whether the passive follow-along session is currently running."""
        return self._auto_focus.active
    def auto_focus_enabled(self) -> bool:
        """Toggle persisted preference; True by default."""
        return self._auto_focus.enabled
    def set_auto_focus_enabled(self, enabled: bool) -> None:
        """Persist the auto-focus preference and apply it to the tracker."""
        from . import pet_prefs

        enabled = bool(enabled)
        pet_prefs.update_pet_ui(self.settings, auto_focus=enabled)
        self._auto_focus.set_enabled(enabled)
        if not enabled:
            self._auto_session_start_wall = None
            self._set_status("已关闭自动专注；需要时手动点专注。")
    def _matched_run_id(self) -> str:
        """Run id attached to the current foreground/watching signal, if any."""
        if not self.run:
            return ""
        if self._match_source in {"auto", "recent"} and self._foreground_matched:
            return str(self.run.get("run_id") or "")
        return ""
    def _observe_auto_focus(self) -> None:
        """Drive the passive session from the latest watching + foreground signal."""
        watching = self._read_watching()
        event = self._auto_focus.observe(
            watching=watching,
            matched_run_id=self._matched_run_id(),
        )
        kind = event.get("event")
        if kind == "enter":
            self._auto_session_start_wall = time.time()
            self._apply_event(["focus"])
            self._set_status("看到你在看课，小页自动陪你专注中。")
            self.autoFocusChanged.emit()
        elif kind == "exit":
            summary = event.get("summary")
            self._record_auto_session(summary)
            self._auto_session_start_wall = None
            if summary is not None:
                self._set_status(summary.message)
            self.autoFocusChanged.emit()
    def _record_auto_session(self, summary: Any) -> None:
        """Write the completed session to the shared study stats.

        The review backend owns ``study_stats``; its import is lazy and any
        failure degrades to a local journal entry so a stats outage never breaks
        the pet.
        """
        seconds = float(getattr(summary, "seconds", 0.0) or 0.0)
        run_ids = list(getattr(summary, "run_ids", []) or [])
        if seconds <= 0:
            return
        started_at = self._auto_session_start_wall
        ended_at = time.time()
        if started_at is None:
            started_at = ended_at - seconds
        started_text = datetime.fromtimestamp(started_at).isoformat(timespec="seconds")
        ended_text = datetime.fromtimestamp(ended_at).isoformat(timespec="seconds")
        try:
            from . import study_stats

            run_label = ",".join(run_ids)[:160]
            key_suffix = "+".join(run_ids)[:120] or "none"
            study_stats.record_study(
                self._open_stats_db(),
                seconds,
                "auto",
                run_id=run_label,
                started_at=started_text,
                ended_at=ended_text,
                dedupe_key=f"auto:{key_suffix}:{int(started_at)}",
            )
        except Exception as exc:
            LOGGER.debug("auto session stats write failed: %s", exc)
            self._journal_auto_session(seconds, run_ids, started_at, ended_at)
    def _open_stats_db(self) -> Any:
        """Open the shared learner DB; kept indirect so the import stays lazy."""
        from .core import Database

        return Database.from_settings(self.settings)
    def _journal_auto_session(
        self,
        seconds: float,
        run_ids: list[str],
        started_at: float,
        ended_at: float,
    ) -> None:
        """Fallback local journal when the shared stats writer is unavailable."""
        try:
            journal = self.settings.data_dir / "auto_focus_sessions.jsonl"
            journal.parent.mkdir(parents=True, exist_ok=True)
            import json

            with journal.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "source": "auto",
                            "seconds": round(seconds, 1),
                            "run_ids": run_ids,
                            "started_at": started_at,
                            "ended_at": ended_at,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError:
            LOGGER.debug("auto session journal write failed", exc_info=True)
    def context_payload(self) -> dict[str, Any]:
        if not self.run:
            watching = self._read_watching()
            if watching and watching["fresh"] and watching["has_video"]:
                title = desktop_theme.brief(watching["title"] or "这个视频", 40)
                state_text = "正在播放" if watching["playing"] else "已暂停"
                return {
                    "has_run": False,
                    "eyebrow": "正在看",
                    "course": title,
                    "meta": f"正在看 {format_timestamp(watching['current_time'])} · {state_text}",
                    "time": format_timestamp(watching["current_time"]),
                    "source": "",
                    "live": bool(watching["playing"]),
                    "section": "",
                    "watching": watching,
                    "voice_warmup": self.voice_warmup(),
                    "voice_timing": self.last_voice_timing,
                    "auto_focus_active": self.auto_focus_active,
                    "auto_focus_enabled": self.auto_focus_enabled(),
                }
            return {
                "has_run": False,
                "eyebrow": "还没接上课程",
                "course": "点「打开网页」导入或生成一节课",
                "meta": "回来后小页就能陪你问",
                "time": format_timestamp(self.t),
                "source": "",
                "live": False,
                "section": "",
                "voice_warmup": self.voice_warmup(),
                "voice_timing": self.last_voice_timing,
                "auto_focus_active": self.auto_focus_active,
                "auto_focus_enabled": self.auto_focus_enabled(),
            }
        title = desktop_theme.brief(str(self.run.get("title") or self.run.get("run_id") or ""), 40)
        try:
            from . import segment_help

            window = segment_help.segment_window(self.run["work_dir"], self.t)
            section = str(window.get("title", "") if window.get("ok") else "").strip()
        except Exception:
            section = ""
        source = self._match_source
        if source == "manual":
            eyebrow = "已换到"
            meta = f"当前 {format_timestamp(self.t)} · 手动选课"
        elif source == "recent":
            eyebrow = "先陪你上"
            meta = f"当前 {format_timestamp(self.t)} · 最近这节 · 没识别到视频也能问"
        else:
            eyebrow = "已接入"
            if self._live:
                reason = str(self.run.get("match_reason") or "").strip()
                suffix = f" · {reason}" if reason else ""
                meta = f"当前 {format_timestamp(self.t)} · 正在跟播{suffix}"
            else:
                meta = f"当前 {format_timestamp(self.t)} · 已接上笔记"
        return {
            "has_run": True,
            "eyebrow": eyebrow,
            "course": title,
            "meta": meta,
            "time": format_timestamp(self.t),
            "source": source,
            "live": self._live,
            "section": section,
            "run_id": str(self.run.get("run_id") or ""),
            "voice_warmup": self.voice_warmup(),
            "voice_timing": self.last_voice_timing,
            "auto_focus_active": self.auto_focus_active,
            "auto_focus_enabled": self.auto_focus_enabled(),
        }
    def runs(self) -> list[dict[str, Any]]:
        try:
            return load_runs(self.settings)
        except Exception:
            return []

    # -- periodic refresh ----------------------------------------------
    def refresh(self) -> None:
        # Quiet mode must not probe the foreground window (privacy: no screen /
        # window snooping while the learner is in a meeting or self-study).
        if not self.dnd:
            try:
                snap = capture_foreground() or {}
            except Exception:
                snap = {}
            try:
                self._apply_foreground(snap)
            except Exception as exc:
                self._set_status(f"识别出错：{type(exc).__name__}: {exc}")
        self._refresh_pending()
        self._refresh_playhead()
        self._observe_auto_focus()
        self.tick_focus()
        self._maybe_rest()
        self.affect = pet_affect.decay(self.affect, time.monotonic())
        self._write_state()
    def _is_own(self, snap: dict[str, Any]) -> bool:
        hwnd = int(snap.get("hwnd") or 0)
        if hwnd and hwnd in self.own_hwnds:
            return True
        title = str(snap.get("title") or "")
        process = str(snap.get("process") or "").lower()
        return title.startswith("课伴") and process in {"python.exe", "pythonw.exe"}
    def _fallback_recent_if_empty(self) -> None:
        if self.run is not None or self._pending_job is not None:
            return
        fallback = recent_run(self.settings)
        if fallback:
            self._foreground_matched = False
            self._select_run(fallback, source="recent")
        else:
            self._set_status("还没有课程笔记；点右上角「打开网页」先导入或生成一节课。")
    def _apply_foreground(self, snap: dict[str, Any]) -> None:
        if not snap or self._is_own(snap):
            self._fallback_recent_if_empty()
            return
        self.snapshot = snap
        match = match_run(self.settings, snap)
        if match and not (self._manual_run_id and self._manual_run_id != match["run_id"]):
            need_follow = (
                not self.run
                or self.run.get("run_id") != match["run_id"]
                or (self._match_source != "auto" and not self._manual_run_id)
                or (self._match_source == "auto" and not self._foreground_matched)
            )
            if need_follow:
                self._foreground_matched = True
                self._select_run(match, source="auto")
            else:
                if self._match_source == "auto":
                    self._foreground_matched = True
            return
        self._maybe_auto_ingest(snap)
        if self.run is not None:
            if self._match_source in {"auto", "recent"} and self._foreground_matched:
                self._foreground_matched = False
                self.contextChanged.emit()
            return
        fallback = recent_run(self.settings)
        if fallback:
            self._foreground_matched = False
            self._select_run(fallback, source="recent")
    def _note_ingest_error(self, url: str, exc: Exception) -> None:
        """Surface auto-ingest failures as readable status instead of swallowing."""
        LOGGER.warning("auto ingest failed url=%s", url, exc_info=True)
        clean = desktop_theme.brief(f"{type(exc).__name__}: {exc}", 80)
        if url:
            self._ingest_cooldown[url] = time.monotonic() + 60.0
        self._set_status(f"识别新视频失败：{clean}；稍后再试。")
    def _start_auto_ingest(self, url: str, title: str, *, manual: bool = False) -> None:
        """Kick off the shared idempotent auto-ingest worker for one URL."""
        self._auto_ingest_url = url
        self._ingest_prompt_url = ""
        self._auto_ingest_active = {"url": url, "manual": bool(manual)}
        if manual:
            self._set_status(f"好的，开始整理《{title}》，你可以继续听课…")
        else:
            self._set_status(f"看到新视频《{title}》，正在自动整理，你可以继续听课…")
        threading.Thread(
            target=self._auto_ingest_worker,
            args=(url,),
            name="classmate-auto-ingest",
            daemon=True,
        ).start()
    def _prompt_auto_ingest(self, url: str, title: str) -> None:
        """Ask the learner to confirm an ingest with real card action buttons."""
        self._ingest_prompt_url = url
        self.pending_action = {
            "kind": "ingest_video",
            "url": url,
            "title": title,
            "label": f"整理《{title}》",
            "confirm": f"看到新视频《{title}》，要现在整理吗？",
            "confirm_label": "整理",
            "cancel_label": "不用",
        }
        run_id = str(self.run["run_id"] or "") if self.run else ""
        prompt = f"看到新视频《{title}》，要现在整理吗？"
        self._append_chat(run_id, {"role": "assistant", "content": prompt, "source": "当前状态"})
        self._set_status("看到新视频：点「整理」开始，或点「不用」本次跳过。")
        self.focusUiChanged.emit()
        self.conversationChanged.emit()
        self._write_state()
    def _maybe_auto_ingest(self, snap: dict[str, Any]) -> None:
        """Auto-attach or ask about a real video page that has no run yet."""
        if self._auto_ingest_active:
            return
        url = ""
        try:
            from .desktop_ingest import (
                allowed_by_preferences,
                classify_video_url,
                detect_video_url,
                find_run_for_url,
                watching_allows_ingest,
            )

            url = detect_video_url(snap)
        except Exception as exc:
            self._note_ingest_error(url, exc)
            return
        if not url:
            return
        # Xiaohongshu text notes / home / search pages must not trigger an
        # ingest: require a fresh watching frame with a real playable video and
        # a URL match before falling through to the policy auto/ask flow.
        try:
            verdict = classify_video_url(url)
            if verdict["kind"] == "xiaohongshu":
                watch_ok, _watch_reason = watching_allows_ingest(self.settings, url)
                if not watch_ok:
                    return
        except Exception as exc:
            self._note_ingest_error(url, exc)
            return
        if url != self._ingest_seen_url:
            # A new page may be asked about again; the previous "不用" is tied to its page.
            self._ingest_seen_url = url
            self._ingest_dismissed_url = ""
        if url in {self._auto_ingest_url, self._ingest_prompt_url, self._ingest_dismissed_url}:
            return
        now = time.monotonic()
        if now < self._ingest_cooldown.get(url, 0.0):
            return
        try:
            cached = self._run_url_cache
            if cached is None or now - cached[0] > 8.0:
                runs = self.runs()
                self._run_url_cache = (now, runs)
            else:
                runs = cached[1]
            if find_run_for_url(runs, url) is not None:
                return
            allowed, policy, reason = allowed_by_preferences(self.settings, url)
        except Exception as exc:
            self._note_ingest_error(url, exc)
            return
        title = desktop_theme.brief(str(snap.get("title") or "新视频"), 30)
        if policy == "ask":
            self._prompt_auto_ingest(url, title)
            return
        if not allowed:
            return
        self._start_auto_ingest(url, title)
    def _auto_ingest_worker(self, url: str) -> None:
        try:
            from .desktop_ingest import submit_auto_ingest, watch_ingest

            submitted = submit_auto_ingest(self.settings, url)
            result = watch_ingest(self.settings, submitted["base"], submitted["job_id"], url)
        except Exception as exc:
            result = {"ok": False, "url": url, "error": f"{type(exc).__name__}: {exc}"}
        self._ingestArrived.emit(result)
    def _on_ingest_result(self, payload: dict[str, Any]) -> None:
        self._auto_ingest_active = None
        url = str(payload.get("url") or "")
        if not payload.get("ok"):
            if url:
                self._ingest_cooldown[url] = time.monotonic() + 120.0
            self._auto_ingest_url = ""
            self._ingest_prompt_url = ""
            error = desktop_theme.brief(str(payload.get("error") or "未知错误"), 100)
            self._set_status(f"新视频没接入成功：{error}")
            LOGGER.warning("auto ingest job failed url=%s error=%s", url, payload.get("error"))
            return
        self._pending_ingest_run = payload
        self._finish_pending_ingest()
    def _finish_pending_ingest(self) -> None:
        payload = self._pending_ingest_run
        if not payload:
            return
        run_id = str(payload.get("run_id") or "")
        url = str(payload.get("url") or "")
        target = None
        for run in self.runs():
            if run_id and run.get("run_id") == run_id:
                target = run
                break
            if url:
                try:
                    from .desktop_ingest import run_matches_url

                    matches = run_matches_url(run, url)
                except Exception:
                    matches = bool(run.get("source_url") and run.get("source_url") == url)
                if matches:
                    target = run
                    break
        if target is None:
            return
        self._pending_ingest_run = None
        self._run_url_cache = None
        self._auto_ingest_url = ""
        self._foreground_matched = True
        self._select_run(target, source="auto")
        title = desktop_theme.brief(str(target.get("title") or target.get("run_id") or ""), 32)
        self._apply_event(["success"], hold_ms=1400)
        self._set_status(f"新视频已自动接入：{title}")

    def _refresh_pending(self) -> None:
        self._finish_pending_ingest()
        if not self._pending_job:
            return
        run_id = str(self._pending_job.get("run_id") or "")
        if not run_id:
            self._pending_job = None
            return
        timeline = self.settings.data_dir / "videos" / run_id / "timeline.json"
        if timeline.exists():
            for run in self.runs():
                if run["run_id"] == run_id:
                    self._pending_job = None
                    self._foreground_matched = False
                    self._select_run(run, source="recent")
                    self._apply_event(["success"], hold_ms=1200)
                    self._set_status("笔记建好了，已经接上。")
                    return

    def _refresh_playhead(self) -> None:
        if not self.run:
            return
        try:
            ui = read_ui_t(self.settings, self.run["run_id"])
            value = float(ui.get("t") or 0.0)
            live = str(ui.get("source") or "") == "player" and bool(ui.get("fresh")) and bool(ui.get("playing"))
            changed = abs(value - self.t) >= 0.15 or live != self._live
            if abs(value - self.t) >= 0.15:
                self.t = value
            self._live = live
            if changed:
                self.contextChanged.emit()
        except Exception:
            pass

    # -- course selection ----------------------------------------------

    def _select_run(self, run: dict[str, Any], *, source: str = "auto") -> None:
        self.run = dict(run)
        self._match_source = source
        if source == "manual":
            self._manual_run_id = str(run.get("run_id") or "")
        elif source == "auto":
            self._manual_run_id = ""
        ui = read_ui_t(self.settings, run["run_id"])
        self.t = float(ui.get("t") or 0.0)
        self._live = str(ui.get("source") or "") == "player" and bool(ui.get("fresh")) and bool(ui.get("playing"))
        # A focus asked against one course must not follow the switch to another.
        # An ingest confirmation belongs to the foreground page, not to a run.
        keep_ingest = self.pending_action if isinstance(self.pending_action, dict) and self.pending_action.get("kind") == "ingest_video" else None
        self._release_pending_preview()
        self.pending_focus = None
        self.focus_flow = None
        self.pending_action = keep_ingest
        self.touch()
        if source == "manual":
            self._set_status("已换到这一节。直接问小页，或者按语音说。")
        elif source == "recent":
            self._set_status("没识别到具体的视频窗口，先接上最近这节；右上角可以换课。")
        else:
            self._set_status("已接上，直接问或者按语音说。")
        self._apply_event(["idle"])
        self.contextChanged.emit()
        self.conversationChanged.emit()
        self._write_state()

    def select_manual(self, run: dict[str, Any]) -> None:
        self._select_run(run, source="manual")

    def use_auto_match(self) -> None:
        self._manual_run_id = ""
        snap = self.snapshot or {}
        match = match_run(self.settings, snap) if snap else None
        if match:
            self._foreground_matched = True
            self._select_run(match, source="auto")
            return
        fallback = recent_run(self.settings) or self.run
        if fallback:
            self._foreground_matched = False
            self._select_run(dict(fallback), source="recent")

    # -- questions ------------------------------------------------------

    def ask(
        self,
        question: str,
        *,
        at_t: float | None = None,
        focus_text: str = "",
        display_text: str = "",
        focus_context: dict[str, Any] | None = None,
        level: str = "",
        strategy: str = "",
        source_kind: str = "",
        images: list[str] | None = None,
        ephemeral_images: bool = False,
    ) -> bool:
        self.touch()
        if self.busy:
            self._set_status("小页还在看上一题，等它说完…")
            return False
        if at_t is not None:
            self.t = max(0.0, float(at_t))
        question = (question or "").strip()
        image_paths, focus_context, source_kind = self._resolve_ask_images(images, focus_context, source_kind)
        if not question:
            from .tutor import DEFAULT_ASK, DEFAULT_IMAGE_ASK

            question = DEFAULT_IMAGE_ASK if image_paths else DEFAULT_ASK
        focus_text = str(focus_text or "").strip()

        # Focus-driven and screenshot turns skip intent routing: they always go
        # to the tutor, never to a meta/action/chat shortcut.
        if focus_context or image_paths:
            intent_key = "study"
        else:
            from .tutor import intent

            intent_key = intent.classify_intent(question, has_run=bool(self.run), settings=self.settings, allow_llm=False)

        # Meta questions answer from run state; with no run they still get a
        # friendly nudge instead of being swallowed. Action/chat/study turns
        # need an opened course.
        if intent_key == "meta":
            return self._handle_meta(question, display_text)
        if not self.run:
            self._set_status("还没有可用的课程笔记；先点「打开网页」导入或生成一节课。")
            return False
        if intent_key == "action":
            return self._handle_action(question, display_text)
        if intent_key == "chat":
            return self._handle_chat(question, display_text)

        run = dict(self.run)
        t = float(self.t)
        history = list(self._chat(run["run_id"]))
        shown = str(display_text or "").strip() or question
        if not focus_context and not image_paths:
            # A plain study turn must not leave an old focus panel hanging.
            self._release_pending_preview()
            self.pending_focus = None
            self.focusUiChanged.emit()
        user_message: dict[str, Any] = {"role": "user", "content": shown, "t": t}
        if image_paths:
            chat_image = persist_chat_image(self.settings.data_dir, str(run["run_id"] or ""), image_paths[0])
            if chat_image:
                user_message["image"] = chat_image
        self._append_chat(run["run_id"], user_message)
        self.last_feedback = None
        self.feedback_recorded = ""
        self.busy = True
        self._apply_event(["working"])
        if image_paths:
            self._set_status("小页正在看你发的截图…")
        elif focus_text:
            self._set_status("小页正在看你圈出来的这一段…")
        else:
            self._set_status(f"小页正在看 {format_timestamp(t)} 附近的字幕和笔记…")
        self.conversationChanged.emit()
        threading.Thread(
            target=self._explain_worker,
            args=(
                run,
                t,
                question,
                history,
                focus_text,
                focus_context,
                level,
                strategy,
                source_kind,
                image_paths,
                ephemeral_images,
            ),
            name="classmate-pet-ask",
            daemon=True,
        ).start()
        return True

    def present_focus(
        self,
        text: str,
        *,
        kind: str = "",
        source_kind: str = "screen",
        timecode: str = "",
        section: str = "",
        before_after: dict[str, Any] | None = None,
        source_label: str = "",
        preview_path: str = "",
    ) -> bool:
        """Resolve a pointed-at snippet into pending focus context (no tutor call)."""
        snippet = " ".join(str(text or "").split())[:1200]
        if not self.run:
            self._set_status("先点「打开网页」导入或生成一节课，再指哪问。")
            return False
        if len(snippet) < 2:
            self._set_status("没看清框里的内容，框紧一点再指一次。")
            return False
        from .tutor import focus_flow

        focus_kind = str(kind or "").strip() or focus_flow.guess_focus_kind(snippet)
        if not timecode:
            timecode = format_timestamp(self.t)
        if not section:
            try:
                from . import segment_help

                window = segment_help.segment_window(self.run["work_dir"], self.t)
                section = str(window.get("title", "") if window.get("ok") else "").strip()
            except Exception:
                section = ""
        try:
            ctx = focus_flow.normalize_focus_context(
                kind=focus_kind,
                content=snippet,
                timecode=timecode,
                section=section,
                before_after=before_after,
            )
        except Exception as exc:
            self._set_status(f"这段内容没读清楚：{desktop_theme.brief(str(exc), 80)}")
            return False
        self._release_pending_preview()
        kept_preview = str(preview_path or "")
        if kept_preview and not Path(kept_preview).is_file():
            kept_preview = ""
        self.pending_focus = {
            "run_id": str(self.run["run_id"] or ""),
            "context": ctx,
            "strategy": "",
            "source_kind": str(source_kind or ""),
            "status": "ready",
            "focus_error": "",
            "source_label": str(source_label or ""),
            "preview_path": kept_preview,
            "image_paths": [],
            "image_only": False,
        }
        self.pending_action = None
        self.focusUiChanged.emit()
        self._set_status("看清了，圈的是这段——点一个按钮，小页就只讲这里。")
        return True

    def focus_area_text(self) -> bool:
        """Read the real on-screen selection through UIA (no focus theft / injection).

        On a usable selection it presents the selected text with
        ``source_kind="area_text"``. A missing/empty selection records an honest
        guide instead of silently running an OCR on a region the learner did not
        box.
        """
        from .desktop_text_select import read_selected_text

        result = read_selected_text()
        if not result.has_text:
            self._pending_focus_error(result.note or "先选中文字再点；或改用截图框选")
            return False
        return self.present_focus(
            result.text,
            kind="text",
            source_kind="area_text",
            section="",
            before_after={"before": [], "after": []},
            source_label="来自：划字 · 选中的文字",
        )

    def update_pending_focus_text(self, text: str) -> bool:
        """Replace the pending focus snippet with an edited value from the card.

        Blank edits are ignored so an empty question never replaces a real
        focus. Returns True when the pending context was updated.
        """
        pending = self.pending_focus
        if not pending or pending.get("status") == "error":
            return False
        if pending.get("image_only"):
            # Screenshot focus has no OCR text to edit; it stays an image.
            return False
        cleaned = str(text or "").strip()
        if not cleaned:
            return False
        ctx = pending.get("context")
        if not isinstance(ctx, dict):
            return False
        ctx["content"] = cleaned[:1200]
        pending["context"] = ctx
        self.focusUiChanged.emit()
        return True

    def _pending_focus_error(self, message: str, source_kind: str = "") -> None:
        """Record an OCR failure as a visible pending-focus error state.

        An empty/blank OCR result must not be submitted as a question; the card
        shows the message and a retry ("重圈") instead of strategy buttons.
        ``source_kind`` keeps the retry on the same picker mode (text OCR vs
        screenshot) instead of silently switching flows.
        """
        run_id = str(self.run["run_id"] or "") if self.run else ""
        self._release_pending_preview()
        self.pending_focus = {
            "run_id": run_id,
            "context": None,
            "strategy": "",
            "source_kind": str(source_kind or "screen"),
            "status": "error",
            "focus_error": str(message or "").strip(),
            "source_label": "",
            "preview_path": "",
            "image_paths": [],
            "image_only": False,
        }
        self._set_status(f"没认出来：{desktop_theme.brief(message, 80)}")
        self.focusUiChanged.emit()

    def ask_strategy(self, strategy: str) -> bool:
        """Kick off the L1 explanation for the pending focus context."""
        if not self.run or not self.pending_focus:
            self._set_status("先圈出一段内容，再选讲法。")
            return False
        if str(self.pending_focus.get("status") or "ready") == "error":
            self._set_status("圈出的内容没认出来，点「重圈」再选讲法。")
            return False
        if str(self.pending_focus.get("run_id") or "") != str(self.run["run_id"] or ""):
            self._release_pending_preview()
            self.pending_focus = None
            self._set_status("已经换课了，重新指一次吧。")
            return False
        if self.busy:
            self._set_status("小页还在讲上一段…")
            return False
        from .tutor import focus_flow

        if self.pending_focus.get("image_only"):
            return self._ask_image_strategy(strategy)
        ctx = self.pending_focus["context"]
        try:
            question = focus_flow.build_strategy_question(strategy, ctx["kind"])
        except ValueError:
            self._set_status("这个讲法现在用不了，换一个试试。")
            return False
        options = focus_flow.strategy_options(ctx["kind"])
        label = next((item["label"] for item in options if item["key"] == strategy), strategy)
        source_kind = str(self.pending_focus.get("source_kind") or "")
        display_text = f"【指这里】{desktop_theme.brief(ctx['content'], 52)} · {label}"
        started = self.ask(
            question,
            focus_text=ctx["content"],
            display_text=display_text,
            focus_context=ctx,
            level="L1",
            strategy=strategy,
            source_kind=source_kind,
        )
        if not started:
            return False
        self.focus_flow = {
            "run_id": str(self.run["run_id"] or ""),
            "context": ctx,
            "level": "L1",
            "strategy": strategy,
            "source_kind": source_kind,
            "explanation_id": "",
            "concept": "",
            "media_id": "",
            "misses": 0,
        }
        self._release_pending_preview()
        self.pending_focus = None
        self.focusUiChanged.emit()
        return True

    def start_video_focus(self) -> bool:
        """Quick "this part" from the current subtitle window (kind=video)."""
        snippet = self._current_subtitle_snippet()
        if snippet is None:
            self._set_status("这一段还没定位到字幕，等字幕出来再试。")
            return False
        return self.present_focus(
            snippet["text"],
            kind="video",
            source_kind="video",
            timecode=snippet["timecode"],
            section=snippet["section"],
            before_after=snippet["before_after"],
            source_label=snippet["source_label"],
        )

    def ask_focus(self, text: str, strategy: str = "what") -> bool:
        """Backward-compatible shortcut: present the snippet then ask a strategy."""
        if not self.present_focus(text):
            return False
        return self.ask_strategy(strategy)

    def _explain_worker(
        self,
        run: dict[str, Any],
        t: float,
        question: str,
        history: list[dict[str, Any]] | None = None,
        focus_text: str = "",
        focus_context: dict[str, Any] | None = None,
        level: str = "",
        strategy: str = "",
        source_kind: str = "",
        images: list[str] | None = None,
        ephemeral_images: bool = False,
    ) -> None:
        result: dict[str, Any]
        image_paths = [str(item) for item in (images or []) if str(item).strip()]
        try:
            from . import segment_help, tutor

            timeline = read_json(Path(run["work_dir"]) / "timeline.json", {}) or {}
            if not isinstance(timeline, dict) or not timeline:
                timeline = {"title": str(run.get("title") or "")}
            window = segment_help.segment_window(run["work_dir"], t)
            concept = str(window.get("title", "") if window.get("ok") else "").strip()[:80]
            meta: dict[str, Any] = {}
            stream_id = str(run["run_id"] or "")
            streamed = {"text": "", "at": 0.0}

            def on_delta(piece: str) -> None:
                streamed["text"] += piece
                now = time.monotonic()
                if now - streamed["at"] >= 0.06 or piece.endswith(("\n", "。", "！", "？", "，", ";", "；")):
                    streamed["at"] = now
                    self._answerDeltaArrived.emit(stream_id, streamed["text"])

            answer = tutor.answer_question(
                self.settings,
                work_dir=run["work_dir"],
                timeline=timeline,
                playhead=t,
                question=question,
                note_text=tutor.note_markdown(run["work_dir"]),
                history=history or [],
                concept=concept,
                meta_out=meta,
                focus_text=focus_text,
                focus_context=focus_context,
                level=level,
                strategy=strategy,
                source_kind=source_kind,
                images=image_paths,
                on_delta=on_delta,
            )
            grounded = bool(meta.get("grounded", False))
            if image_paths:
                source = "依据截图"
            elif focus_context or grounded:
                source = "依据课程"
            else:
                source = "通用"
            result = {
                "ok": True,
                "run_id": run["run_id"],
                "question": question,
                "answer": answer,
                "t": t,
                "focus": bool(focus_text or image_paths),
                "intent": "study",
                "source": source,
                "level": level,
                "strategy": str(strategy or ""),
                "source_kind": str(source_kind or ""),
                "focus_context": focus_context,
                "image_count": len(image_paths),
                "feedback": {
                    "concept": str(meta.get("concept") or concept)[:80],
                    "explanation_id": str(meta.get("explanation_id") or ""),
                    "media_id": str(meta.get("media_id") or run["run_id"]),
                    "core": bool(meta.get("core")),
                },
                "segment": {
                    "start": format_timestamp(float(window.get("start", 0))) if window.get("ok") else "",
                    "end": format_timestamp(float(window.get("end", 0))) if window.get("ok") else "",
                    "title": str(window.get("title", "")) if window.get("ok") else "",
                },
            }
        except Exception as exc:
            result = {
                "ok": False,
                "run_id": run["run_id"],
                "question": question,
                "error": f"{type(exc).__name__}: {exc}",
                "t": t,
                "intent": "study",
                "source": "依据截图" if image_paths else "依据课程",
            }
        finally:
            if ephemeral_images:
                # One-shot screenshot crop: delete after the vision call has
                # consumed it. Only touch classmate's own temp crops.
                for item in image_paths:
                    target = Path(item)
                    if target.name.startswith("pet_pick_"):
                        try:
                            target.unlink(missing_ok=True)
                        except OSError:
                            pass
        self._answerArrived.emit(result)

    def _on_answer(self, result: dict[str, Any]) -> None:
        self.busy = False
        run_id = str(result.get("run_id") or "")
        current = bool(self.run and self.run.get("run_id") == run_id)
        if result.get("ok"):
            answer = str(result.get("answer") or "").strip()
            source = str(result.get("source") or "依据课程")
            self._replace_stream_message(run_id, answer, source=source)
            self.last_answer = answer
            if current:
                self._backfill_focus_flow(result)
                self._remember_feedback_offer(result, run_id)
            else:
                self.focus_flow = None
                self.pending_focus = None
                self.last_feedback = None
                self.feedback_recorded = ""
            self._apply_event(["success"], hold_ms=1400)
            self._note_affect(pet_affect.FACT_ANSWERED)
            self._set_status("小页看完截图，回答好啦。" if result.get("image_count") else "小页看完这一段，回答好啦。")
        else:
            self.last_feedback = None
            self.feedback_recorded = ""
            if not current:
                self.focus_flow = None
                self.pending_focus = None
            error = desktop_theme.brief(str(result.get("error") or "未知错误"), 200)
            self._replace_stream_message(
                run_id,
                f"小页暂时没回应：{error}",
                source="",
                error=True,
            )
            self._apply_event(["error"])
            self._note_affect(pet_affect.FACT_ANSWERED_ERROR)
            self._set_status(f"没解释成：{desktop_theme.brief(error, 90)}")
        if current:
            self.conversationChanged.emit()
        self.answerReady.emit(result)
        self._write_state()

    def _backfill_focus_flow(self, result: dict[str, Any]) -> None:
        flow = self.focus_flow
        if not flow:
            return
        info = result.get("feedback") if isinstance(result.get("feedback"), dict) else {}
        explanation_id = str(info.get("explanation_id") or "")
        concept = str(info.get("concept") or "").strip()[:80]
        media_id = str(info.get("media_id") or "")
        if explanation_id:
            flow["explanation_id"] = explanation_id
        if concept:
            flow["concept"] = concept
        if media_id:
            flow["media_id"] = media_id

    def _remember_feedback_offer(self, result: dict[str, Any], run_id: str) -> None:
        info = result.get("feedback") if isinstance(result.get("feedback"), dict) else {}
        concept = str(info.get("concept") or "").strip()[:80]
        if not concept:
            segment = result.get("segment") if isinstance(result.get("segment"), dict) else {}
            concept = str(segment.get("title") or "").strip()[:80]
        self.feedback_recorded = ""
        if not concept:
            self.last_feedback = None
            return
        self.last_feedback = {
            "concept": concept,
            "explanation_id": str(info.get("explanation_id") or ""),
            "media_id": str(info.get("media_id") or run_id),
        }

    def feedback_state(self) -> dict[str, str]:
        offer = self.last_feedback or {}
        return {
            "visible": "1" if offer else "",
            "recorded": self.feedback_recorded,
            "concept": str(offer.get("concept") or ""),
        }

    def record_feedback(self, signal: str) -> bool:
        """Persist the pet card's "got it / not yet" as a learner signal."""
        if signal not in {"just_right", "not_understood"}:
            return False
        if not self.last_feedback or self.feedback_recorded:
            return False
        if signal == "just_right" and self.focus_flow:
            # A positive verdict inside an active flow closes it once, the same
            # as the ladder's "够了" button; do not record a second signal.
            return self._finish_focus_enough(self.focus_flow)
        if signal == "not_understood" and self.focus_flow:
            self.focus_flow["misses"] = int(self.focus_flow.get("misses", 0)) + 1
        try:
            from .core import Database
            from .core.migrations import LATEST_VERSION
            from .learner import LearnerRepository

            db = Database.from_settings(self.settings)
            if not db.path.is_file() or db.version() < LATEST_VERSION:
                raise RuntimeError("学习数据库还没升级")
            detail: dict[str, Any] = {}
            if self.last_feedback.get("explanation_id"):
                detail["explanation_id"] = self.last_feedback["explanation_id"]
            out = LearnerRepository(db).record_signal(
                self.last_feedback["concept"],
                signal,
                source_ref="pet:ask",
                media_id=self.last_feedback.get("media_id", ""),
                detail=detail,
            )
        except Exception as exc:
            self._set_status(f"反馈还没记上：{desktop_theme.brief(str(exc), 90)}")
            return False
        self.feedback_recorded = signal
        fact = (
            pet_affect.FACT_FEEDBACK_JUST_RIGHT
            if signal == "just_right"
            else pet_affect.FACT_FEEDBACK_NOT_UNDERSTOOD
        )
        self._note_affect(fact)
        label = "懂了" if signal == "just_right" else "还没懂"
        self._set_status(f"已记下「{out['concept']}」：{label}，掌握度 {round(float(out['mastery']) * 100)}%。")
        self.conversationChanged.emit()
        self._write_state()
        return True

    # -- voice: recording, preview and transcription live in PetVoiceMixin --

    # -- focus / quiet modes -------------------------------------------

    def start_focus(self, kind: str = "focus", minutes: int | None = None) -> None:
        from .tutor import intent

        self.touch()
        if minutes is None:
            self.focus.start(kind)
        else:
            minutes = int(minutes)
            if not (intent.MIN_FOCUS_MINUTES <= minutes <= intent.MAX_FOCUS_MINUTES):
                self._set_status("目前专注支持 1–180 分钟，换个时长再叫我吧。")
                return
            self.focus.start(kind, duration_seconds=minutes * 60)
        self._last_focus_text = self.focus.status_text()
        minutes = max(1, self.focus.duration // 60)
        if kind == "break":
            self._set_status(f"休息 {minutes} 分钟，小页陪你放空一下～")
        else:
            self._set_status(f"开始专注 {minutes} 分钟，小页陪你安静学习～")
        self.focusChanged.emit()
        self._apply_event(["success"], hold_ms=1200)
        self._note_affect(pet_affect.FACT_FOCUS_STARTED)
        self._write_state()

    def stop_focus(self) -> None:
        if not self.focus.active():
            return
        self.focus.stop()
        self._last_focus_text = ""
        self.focusChanged.emit()
        self._note_affect(pet_affect.FACT_FOCUS_ABANDONED)
        self._set_status("计时结束啦，回到陪课状态。")
        self._write_state()

    def tick_focus(self, now: float | None = None) -> str:
        was_active = self.focus.active()
        text = self.focus.status_text(now)
        event = self.focus.tick(now)
        if event:
            self._last_focus_text = ""
            self.focusChanged.emit()
            message = "专注完成啦！休息五分钟吧～" if event == "focus" else "休息结束，继续加油～"
            self._set_status(message)
            if not self.dnd:
                self._apply_event(["success"], hold_ms=1800)
            self._note_affect(pet_affect.FACT_FOCUS_DONE)
            self.focusFinished.emit(event)
            self._write_state()
            return event
        if was_active and self.focus.active() and text != self._last_focus_text:
            self._last_focus_text = text
            self.focusChanged.emit()
        return ""

    def set_dnd(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self.dnd:
            return
        self.dnd = enabled
        if enabled:
            self._set_status("已开启勿扰：小页不主动冒泡，也不随机做动作。")
        else:
            self._set_status("勿扰已关闭。")
        self.dndChanged.emit(self.dnd)
        self._write_state()

    # -- actions / state file ------------------------------------------

    def set_ask_open(self, open_: bool) -> None:
        self.ask_open = bool(open_)
        self._write_state()

    def open_site(self, seconds: float | None = None) -> None:
        """Open the SPA today station.

        The landing address is the neutral ``/today`` station: it carries no
        run_id / classroom / playhead query. The ``seconds`` argument is kept
        for signal-call compatibility but no playhead is written here.
        """
        if self._opening_web:
            self._set_status("网页正在启动，请稍等…")
            return
        self._opening_web = True
        self._set_status("正在打开网页（本地服务按需启动）…")
        threading.Thread(
            target=self._open_web_worker,
            name="classmate-open-web",
            daemon=True,
        ).start()

    def _open_web_worker(self) -> None:
        try:
            import webbrowser

            from .launcher import ensure_api_running, last_api_error, web_base_url

            ready, base = ensure_api_running(self.settings)
            if not ready:
                self._webReady.emit(False, last_api_error(base) or "本地服务没有启动")
                return
            target = f"{base.rstrip('/')}/today"
            try:
                ok = bool(webbrowser.open(target))
            except Exception as exc:
                ok, message = False, f"{type(exc).__name__}: {exc}"
            else:
                message = "" if ok else f"浏览器没有响应，请手动打开 {target}"
            self._webReady.emit(ok, message)
        except Exception as exc:
            self._webReady.emit(False, f"{type(exc).__name__}: {exc}")

    def _on_web_ready(self, ok: bool, message: str = "") -> None:
        self._opening_web = False
        if ok:
            self._set_status("网页已打开：小页旁边的新课堂。")
            return
        detail = f"：{message}" if message else "；详情看 data/logs/api_fast.err.log"
        self._set_status(f"网页没打开{detail}")

    def _write_state(self) -> None:
        geo = self.geometry_provider() if self.geometry_provider else {}
        card_geo = self.card_geometry_provider() if self.card_geometry_provider else {}
        payload = {
            "ts": time.time(),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "pid": os.getpid(),
            "hotkey": self.hotkey_spec,
            "engine": "pyside6",
            "foreground": {
                "title": str(self.snapshot.get("title") or ""),
                "process": str(self.snapshot.get("process") or ""),
                "url": str(self.snapshot.get("url") or ""),
            },
            "run_id": self.run["run_id"] if self.run else "",
            "run_title": self.run["title"] if self.run else "",
            "match_source": self._match_source,
            "manual_run_id": self._manual_run_id,
            "t": self.t,
            "playhead": read_ui_t(self.settings, self.run["run_id"]) if self.run else {},
            "status": self.status,
            "voice_warmup": self.voice_warmup(),
            "auto_focus_active": self.auto_focus_active,
            "auto_focus_enabled": self.auto_focus_enabled(),
            "last_answer": desktop_theme.brief(self.last_answer, 600),
            "hotkey_error": self.hotkey_error,
            "panel_open": self.ask_open,
            "orb": bool(geo),
            "orb_pos": {"x": geo.get("x", 0), "y": geo.get("y", 0)} if geo else {},
            "pet_state": self.pet_state,
            "pet_bounds": geo,
            "ask_bounds": card_geo,
            "focus": self.focus.snapshot(),
            "dnd": self.dnd,
            "affect": self.affect.affect,
            "affect_note": self.affect.note,
        }
        try:
            write_desktop_state(self.settings, payload)
        except Exception:
            pass
