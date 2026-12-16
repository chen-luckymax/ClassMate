"""State and backend bridge for the PySide6 desktop pet.

The UI layer (``pet_window``) only paints and collects input. This controller
owns course matching, playhead sync, tutor requests, microphone capture and
``desktop_state.json`` so the desktop pet never needs the old Tk window.
"""

from __future__ import annotations

import os
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from . import desktop_theme
from .config import Settings
from .desktop_runs import (
    capture_foreground,
    load_runs,
    match_run,
    read_ui_t,
    recent_run,
    write_desktop_state,
    write_ui_t,
)
from .pet_focus import FocusTimer
from .utils import format_timestamp, read_json

MAX_HISTORY_MESSAGES = 40

QUICK_PROMPTS = {
    "这段没懂": "这一段我没太懂，请用大白话结合当前字幕和笔记讲清楚。",
    "举个例子": "请结合我刚才看到的内容，举一个生活化的例子帮助理解。",
    "总结一下": "请用三句话总结当前这一段的核心内容。",
    "考考我": "请根据当前这一段内容出一道小题考我，先不要公布答案。",
}


class PetController(QObject):
    stateChanged = Signal(str)
    statusChanged = Signal(str)
    contextChanged = Signal()
    conversationChanged = Signal()
    voiceChanged = Signal()
    answerReady = Signal(dict)
    hotkeyPressed = Signal()
    focusChanged = Signal()
    focusFinished = Signal(str)
    dndChanged = Signal(bool)
    _answerArrived = Signal(dict)
    _voiceArrived = Signal(dict)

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
        self.snapshot: dict[str, Any] = {}
        self.busy = False
        self.last_answer = ""
        self.conversations: dict[str, list[dict[str, Any]]] = {}
        self.pet_state = "idle"
        self.status = "正在找正在看的课…"
        self.recorder: Any = None
        self.recording = False
        self.voice_busy = False
        self.hotkey_error = ""
        self.ask_open = False
        self.own_hwnds: set[int] = set()
        self.geometry_provider: Any = None
        self.card_geometry_provider: Any = None
        self._last_activity = time.monotonic()
        self.focus = FocusTimer()
        self.dnd = False
        self._last_focus_text = ""
        self._answerArrived.connect(self._on_answer)
        self._voiceArrived.connect(self._on_voice_result)

    # -- state / helpers ------------------------------------------------

    def _set_status(self, text: str) -> None:
        text = str(text or "")
        if text == self.status:
            return
        self.status = text
        self.statusChanged.emit(text)

    def _set_state(self, state: str, *, hold_ms: int = 0) -> None:
        self.pet_state = state
        self.stateChanged.emit(state)
        if hold_ms > 0:
            QTimer.singleShot(hold_ms, lambda value=state: self._revert_state(value))

    def _revert_state(self, state: str) -> None:
        if self.pet_state == state and not self.busy and not self.recording and not self.voice_busy:
            self._set_state("idle")

    def touch(self) -> None:
        self._last_activity = time.monotonic()
        if self.pet_state == "sleep":
            self._set_state("idle")

    def _maybe_rest(self) -> None:
        if self.pet_state != "idle" or self.busy or self.recording or self.voice_busy:
            return
        if self.dnd or self.focus.active():
            return
        if time.monotonic() - self._last_activity >= 240:
            self._set_state("sleep")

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

    def context_payload(self) -> dict[str, Any]:
        if not self.run:
            return {
                "has_run": False,
                "eyebrow": "还没接上课程",
                "course": "点「打开网页」导入或生成一节课",
                "meta": "回来后小页就能陪你问",
                "time": format_timestamp(self.t),
                "source": "",
                "live": False,
            }
        title = desktop_theme.brief(str(self.run.get("title") or self.run.get("run_id") or ""), 40)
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
            "run_id": str(self.run.get("run_id") or ""),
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
        self.tick_focus()
        self._maybe_rest()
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
        if self.run is not None:
            if self._match_source in {"auto", "recent"} and self._foreground_matched:
                self._foreground_matched = False
                self.contextChanged.emit()
            return
        fallback = recent_run(self.settings)
        if fallback:
            self._foreground_matched = False
            self._select_run(fallback, source="recent")

    def _refresh_pending(self) -> None:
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
                    self._set_state("happy", hold_ms=1200)
                    self._set_status("笔记建好了，已经接上。")
                    return

    def _refresh_playhead(self) -> None:
        if not self.run:
            return
        try:
            ui = read_ui_t(self.settings, self.run["run_id"])
            value = float(ui.get("t") or 0.0)
            live = str(ui.get("source") or "") == "player" and bool(ui.get("fresh"))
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
        self._live = str(ui.get("source") or "") == "player" and bool(ui.get("fresh"))
        self.touch()
        if source == "manual":
            self._set_status("已换到这一节。直接问小页，或者按语音说。")
        elif source == "recent":
            self._set_status("没识别到具体的视频窗口，先接上最近这节；右上角可以换课。")
        else:
            self._set_status("已接上，直接问或者按语音说。")
        self._set_state("idle")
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

    def ask(self, question: str, *, at_t: float | None = None) -> bool:
        self.touch()
        if not self.run:
            self._set_status("还没有可用的课程笔记；先点「打开网页」导入或生成一节课。")
            return False
        if self.busy:
            self._set_status("小页还在看上一题，等它说完…")
            return False
        if at_t is not None:
            self.t = max(0.0, float(at_t))
        question = (question or "").strip()
        if not question:
            from .tutor import DEFAULT_ASK

            question = DEFAULT_ASK
        run = dict(self.run)
        t = float(self.t)
        history = list(self._chat(run["run_id"]))
        self._append_chat(run["run_id"], {"role": "user", "content": question, "t": t})
        self.busy = True
        self._set_state("think")
        self._set_status(f"小页正在看 {format_timestamp(t)} 附近的字幕和笔记…")
        self.conversationChanged.emit()
        threading.Thread(
            target=self._explain_worker,
            args=(run, t, question, history),
            name="classmate-pet-ask",
            daemon=True,
        ).start()
        return True

    def _explain_worker(
        self,
        run: dict[str, Any],
        t: float,
        question: str,
        history: list[dict[str, Any]] | None = None,
    ) -> None:
        result: dict[str, Any]
        try:
            from . import segment_help, tutor

            timeline = read_json(Path(run["work_dir"]) / "timeline.json", {}) or {}
            if not isinstance(timeline, dict) or not timeline:
                timeline = {"title": str(run.get("title") or "")}
            window = segment_help.segment_window(run["work_dir"], t)
            answer = tutor.answer_question(
                self.settings,
                work_dir=run["work_dir"],
                timeline=timeline,
                playhead=t,
                question=question,
                note_text=tutor.note_markdown(run["work_dir"]),
                history=history or [],
            )
            result = {
                "ok": True,
                "run_id": run["run_id"],
                "question": question,
                "answer": answer,
                "t": t,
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
            }
        self._answerArrived.emit(result)

    def _on_answer(self, result: dict[str, Any]) -> None:
        self.busy = False
        run_id = str(result.get("run_id") or "")
        current = bool(self.run and self.run.get("run_id") == run_id)
        if result.get("ok"):
            answer = str(result.get("answer") or "").strip()
            self._append_chat(run_id, {"role": "assistant", "content": answer})
            self.last_answer = answer
            self._set_state("happy", hold_ms=1400)
            self._set_status("小页看完这一段，回答好啦。")
        else:
            error = desktop_theme.brief(str(result.get("error") or "未知错误"), 200)
            self._append_chat(
                run_id,
                {"role": "assistant", "content": f"小页暂时没回应：{error}", "error": True},
            )
            self._set_state("idle")
            self._set_status(f"没解释成：{desktop_theme.brief(error, 90)}")
        if current:
            self.conversationChanged.emit()
        self.answerReady.emit(result)
        self._write_state()

    # -- voice ----------------------------------------------------------

    def toggle_voice(self) -> None:
        self.touch()
        if not self.run:
            self._set_status("还没有可用的课程笔记；先点「打开网页」导入一节课，再用语音问。")
            return
        if self.voice_busy:
            return
        if self.recorder is not None:
            recorder = self.recorder
            self.recorder = None
            self.recording = False
            self.voice_busy = True
            self.voiceChanged.emit()
            self._set_state("think")
            self._set_status("小页正在把你说的转成文字…")
            audio, error = recorder.stop()
            if error:
                self.voice_busy = False
                self.voiceChanged.emit()
                self._set_state("idle")
                self._set_status(f"没录上音：{error}")
                return
            if getattr(audio, "size", 0) == 0:
                self.voice_busy = False
                self.voiceChanged.emit()
                self._set_state("idle")
                self._set_status("没录到声音，再试一次。")
                return
            run = dict(self.run)
            t = float(self.t)
            threading.Thread(
                target=self._voice_worker,
                args=(run, t, audio),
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
            self._set_state("idle")
            self._set_status(f"语音打不开：{type(exc).__name__}: {exc}")
            self.voiceChanged.emit()
            return
        self.recorder = recorder
        self.recording = True
        self._set_state("listen")
        self._set_status("正在听你说… 说完再点一次「停止」发送。")
        self.voiceChanged.emit()
        QTimer.singleShot(700, self._voice_ready_check)

    def _voice_ready_check(self) -> None:
        recorder = self.recorder
        if recorder is None:
            return
        if recorder.error and not recorder.busy():
            error = recorder.error
            self.recorder = None
            self.recording = False
            self._set_state("idle")
            self._set_status(f"没录上音：{error}")
            self.voiceChanged.emit()

    def _voice_worker(self, run: dict[str, Any], t: float, audio: Any) -> None:
        try:
            from .desktop_voice import transcribe_recording

            text = transcribe_recording(audio, self.settings)
            self._voiceArrived.emit(
                {"ok": True, "run_id": run["run_id"], "t": t, "text": (text or "").strip()}
            )
        except Exception as exc:
            self._voiceArrived.emit(
                {"ok": False, "run_id": run["run_id"], "error": f"{type(exc).__name__}: {exc}"}
            )

    def _on_voice_result(self, payload: dict[str, Any]) -> None:
        self.voice_busy = False
        self.recording = False
        self.recorder = None
        self.voiceChanged.emit()
        if not payload.get("ok"):
            self._set_state("idle")
            self._set_status(f"语音转文字失败：{payload.get('error') or '未知错误'}")
            return
        text = str(payload.get("text") or "").strip()
        if not text:
            self._set_state("idle")
            self._set_status("没听清，再说一次试试。")
            return
        if not self.run or str(payload.get("run_id") or "") != self.run.get("run_id"):
            self._set_state("idle")
            self._set_status(f"听到「{desktop_theme.brief(text, 30)}」，但已经换了一节课。")
            return
        self.t = float(payload.get("t") or self.t)
        self.ask(text, at_t=self.t)

    def cancel_voice(self) -> None:
        recorder = self.recorder
        self.recorder = None
        self.recording = False
        if recorder is not None:
            try:
                recorder.stop()
            except Exception:
                pass

    # -- focus / quiet modes -------------------------------------------

    def start_focus(self, kind: str = "focus") -> None:
        self.touch()
        self.focus.start(kind)
        self._last_focus_text = self.focus.status_text()
        minutes = max(1, self.focus.duration // 60)
        if kind == "break":
            self._set_status(f"休息 {minutes} 分钟，小页陪你放空一下～")
        else:
            self._set_status(f"开始专注 {minutes} 分钟，小页陪你安静学习～")
        self.focusChanged.emit()
        self._set_state("happy", hold_ms=1200)
        self._write_state()

    def stop_focus(self) -> None:
        if not self.focus.active():
            return
        self.focus.stop()
        self._last_focus_text = ""
        self.focusChanged.emit()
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
                self._set_state("happy", hold_ms=1800)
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
        if not self.run:
            webbrowser.open("http://127.0.0.1:8501/")
            return
        if seconds is not None:
            self.t = max(0.0, float(seconds))
            write_ui_t(self.settings, self.run["run_id"], self.t, source="ui")
            self.contextChanged.emit()
        webbrowser.open(f"http://127.0.0.1:8501/?run={self.run['run_id']}&t={int(self.t)}")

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
        }
        try:
            write_desktop_state(self.settings, payload)
        except Exception:
            pass