"""Desktop companion: global hotkey, floating window, foreground detection.

The browser UI is good when the learner is already inside it. This module is for
the other 90% of the time: the video is in a browser or a local player, the note
is somewhere else, and the learner does not want to alt-tab to ask one question.

Design constraints, learned the hard way:

* Streamlit cannot receive a global hotkey. The desktop helper is a separate
  process and writes a small state file; Streamlit only reads it.
* A floating window must not steal focus every second. It only updates labels.
* "What are you watching" is guessed from the foreground window title/process
  and, when ``uiautomation`` is installed, the browser address bar. It is a
  guess, so the UI always shows what it matched and lets the learner override
  the timestamp.
* A global hotkey is registered with ``RegisterHotKey`` on a dedicated thread;
  Tkinter owns the main thread. Calls from that thread go through a queue.
"""

from __future__ import annotations

import ctypes
import os
import queue
import re
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

try:  # Windows-only; the rest of the module stays importable elsewhere.
    from ctypes import wintypes
except ImportError:  # pragma: no cover - non-Windows
    wintypes = None  # type: ignore[assignment]

from . import desktop_theme
from .config import Settings
from .desktop_practice import PracticeWindow, describe_result, load_run_exercises
from .desktop_ui import PanelUIMixin
from .desktop_runs import (
    _now,
    capture_foreground,
    desktop_command_path,
    is_video_url,
    load_runs,
    match_run,
    read_desktop_state,
    read_ui_t,
    recent_run,
    strip_browser_suffix,
    write_desktop_command,
    write_desktop_state,
    write_ui_t,
)
from .utils import format_timestamp, parse_timestamp, read_json

# ---------------------------------------------------------------------------
# Global hotkey constants
# ---------------------------------------------------------------------------

HOTKEY_ID = 0xCA11
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Return (modifiers, virtual-key) for ``ctrl+alt+c`` style strings."""
    mods = 0
    vk: int | None = None
    parts = [part.strip().lower() for part in (spec or "").replace(" ", "").split("+") if part.strip()]
    if not parts:
        raise ValueError("热键不能为空")
    for part in parts:
        if part in {"ctrl", "control"}:
            mods |= MOD_CONTROL
        elif part in {"alt"}:
            mods |= MOD_ALT
        elif part in {"shift"}:
            mods |= MOD_SHIFT
        elif part in {"win", "windows", "meta"}:
            mods |= MOD_WIN
        elif len(part) == 1 and part.isalpha():
            vk = ord(part.upper())
        elif len(part) == 1 and part.isdigit():
            vk = ord(part)
        elif re.fullmatch(r"f(?:[1-9]|1[0-9]|2[0-4])", part):
            vk = 0x70 + int(part[1:]) - 1
        else:
            raise ValueError(f"不认识的键：{part}")
    if not mods or vk is None:
        raise ValueError("热键至少要有一个修饰键和一个主键，例如 ctrl+alt+c")
    return mods, vk


class HotkeyListener(threading.Thread):
    """RegisterHotKey on its own message loop. Daemon: process exit cleans up."""

    def __init__(self, callback, spec: str = "ctrl+alt+c") -> None:
        super().__init__(name="classmate-hotkey", daemon=True)
        self.callback = callback
        self.spec = spec
        self.modifiers, self.vk = parse_hotkey(spec)
        self.error = ""

    def run(self) -> None:
        if os.name != "nt":
            self.error = "全局热键只支持 Windows"
            return
        user32 = ctypes.windll.user32
        user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        user32.RegisterHotKey.restype = ctypes.c_int
        if not user32.RegisterHotKey(None, HOTKEY_ID, self.modifiers | MOD_NOREPEAT, self.vk):
            self.error = f"热键 {self.spec} 注册失败（可能被其他程序占用）"
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)


# ---------------------------------------------------------------------------
# Floating ball + panel
# ---------------------------------------------------------------------------


class FloatingAssistant(PanelUIMixin):
    """A desktop companion made of two pieces: an always-there floating ball
    and a warm reading/chat panel opened by clicking the ball or pressing the
    global hotkey. All Tk work stays on the main thread."""

    PANEL_WIDTH = 436
    PANEL_HEIGHT = 646
    ORB_SIZE = 64
    TRANSPARENT_KEY = "#010203"

    def __init__(
        self,
        settings: Settings,
        *,
        hotkey: str | None = "ctrl+alt+c",
        hidden: bool = False,
        root: Any = None,
    ) -> None:
        import tkinter as tk

        self.tk = tk
        self.settings = settings
        self.hotkey_spec = hotkey or ""
        self.snapshot: dict[str, Any] = {}
        self.run: dict[str, Any] | None = None
        self.t = 0.0
        self._time_dirty = False
        self.pending_job: dict[str, Any] | None = None
        self.exercises: list[Any] = []
        self.practice_window: Any = None
        self.queue: queue.Queue[Any] = queue.Queue()
        self._last_answer = ""
        self._drag_origin = (0, 0)
        self._closed = False
        self._owns_root = root is None
        self._refresh_job: Any = None
        self._queue_job: Any = None
        self.conversations: dict[str, list[dict[str, Any]]] = {}
        self._answer_busy = False
        self._answer_links: list[tuple[str, float]] = []
        self.recorder: Any = None
        self.orb: Any = None
        self.orb_canvas: Any = None
        self._orb_visible = False
        self._orb_dragged = False
        self._orb_origin = (0, 0)
        self._orb_status_item: Any = None
        self._orb_tip: Any = None
        self._panel_shown = False
        self._match_source = ""
        self._manual_run_id = ""
        self._foreground_matched = False
        self.header_mascot: Any = None
        self.orb_mascot: Any = None

        if root is None:
            desktop_theme.enable_dpi_awareness()
            self.root = tk.Tk()
            self.root.title("课伴")
            self.root.overrideredirect(True)
            self.root.attributes("-topmost", True)
            self.root.attributes("-alpha", 1.0)
            self.root.configure(bg=desktop_theme.PAPER)
            self.root.protocol("WM_DELETE_WINDOW", self.hide)
            desktop_theme.apply_window_icon(self.root)
        else:
            self.root = root

        self.panel_width = desktop_theme.px(self.PANEL_WIDTH)
        self.panel_height = desktop_theme.px(self.PANEL_HEIGHT)
        try:
            self.panel_height = min(self.panel_height, max(desktop_theme.px(420), int(self.root.winfo_screenheight()) - desktop_theme.px(72)))
            self.panel_width = min(self.panel_width, max(desktop_theme.px(320), int(self.root.winfo_screenwidth()) - desktop_theme.px(24)))
        except Exception:
            pass

        self._build()
        self._bind_shortcuts()
        if self._owns_root:
            self._build_orb()
        self._place_window()
        if hidden:
            self.root.withdraw()
            self._panel_shown = False
        else:
            self._panel_shown = True

        self.hotkey: HotkeyListener | None = None
        if hotkey:
            self.hotkey = HotkeyListener(lambda: self.queue.put("toggle"), hotkey)
            self.hotkey.start()
        self._refresh_job = self.root.after(400, self._refresh)
        self._queue_job = self.root.after(120, self._poll_queue)

    # -- refresh / state -------------------------------------------------

    def _poll_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                item = self.queue.get_nowait()
                if item == "toggle":
                    self.toggle()
                elif isinstance(item, tuple) and item:
                    kind = item[0]
                    if kind == "answer":
                        self._on_answer(item[1])
                    elif kind == "voice_text":
                        self._on_voice_text(item[1])
                    elif kind == "voice_error":
                        self._reset_voice_button()
                        self._set_mascot_state("idle")
                        self.status_var.set(str(item[1]))
                    elif kind == "show":
                        self.show_panel()
        except queue.Empty:
            pass
        self._check_command()
        if not self._closed:
            self._queue_job = self.root.after(120, self._poll_queue)

    def _check_command(self) -> None:
        try:
            path = desktop_command_path(self.settings)
            if not path.exists():
                return
            command = read_json(path, {}) or {}
            try:
                path.unlink()
            except OSError:
                pass
            if isinstance(command, dict) and str(command.get("action") or "") == "show":
                self.show_panel()
        except Exception:
            pass

    def _is_own(self, snap: dict[str, Any]) -> bool:
        """True when the foreground window is this app rather than the video."""
        hwnd = int(snap.get("hwnd") or 0)
        if hwnd:
            try:
                if hwnd == int(self.root.winfo_id() or 0):
                    return True
                for child in self.root.winfo_children():
                    if isinstance(child, self.tk.Toplevel) and int(child.winfo_id() or 0) == hwnd:
                        return True
                if self.orb is not None and self.orb.winfo_exists() and hwnd == int(self.orb.winfo_id() or 0):
                    return True
            except Exception:
                pass
        title = str(snap.get("title") or "")
        process = str(snap.get("process") or "").lower()
        return title.startswith("课伴") and process in {"python.exe", "pythonw.exe"}

    def _refresh(self) -> None:
        if self._closed:
            return
        try:
            snap = capture_foreground()
            self._apply_foreground(snap)
            self._refresh_pending()
            self._refresh_playhead()
            self._write_state()
        except Exception as exc:
            self.status_var.set(f"识别出错：{type(exc).__name__}: {exc}")
        if not self._closed:
            self._refresh_job = self.root.after(1500, self._refresh)

    def _apply_foreground(self, snap: dict[str, Any]) -> None:
        """Attach the matching course; otherwise keep the current one attached.

        Alt-tabbing to another app (Doubao, notes, WeChat) must never turn the
        companion into an empty shell. The course stays sticky; only an explicit
        match for a different course switches it.
        """
        if not snap or self._is_own(snap):
            if self.run is None and not self.pending_job:
                fallback = recent_run(self.settings)
                if fallback:
                    self._foreground_matched = False
                    self._select_run(fallback, source="recent")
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
                self._refresh_exercises()
            return
        if self.run is not None:
            if self._match_source in {"auto", "recent"} and self._foreground_matched:
                self._foreground_matched = False
                self.meta_var.set(
                    f"当前 {format_timestamp(self.t)} · 已保留这节课 · 可直接问我"
                )
            return
        fallback = recent_run(self.settings)
        if fallback:
            self._foreground_matched = False
            self._select_run(fallback, source="recent")
        elif not self.pending_job:
            self._clear_run()

    def _refresh_exercises(self) -> None:
        if not self.run:
            self.exercises = []
            self.practice_btn.configure(state="disabled", text="这节课暂无练习")
            return
        try:
            self.exercises = load_run_exercises(self.run["work_dir"])
        except Exception:
            self.exercises = []
        if self.exercises:
            self.practice_btn.configure(
                state="normal",
                text=f"练一题 · {len(self.exercises)} 题",
            )
        else:
            self.practice_btn.configure(state="disabled", text="这节课暂无练习")

    def _select_run(self, run: dict[str, Any], *, source: str = "auto") -> None:
        previous = self.run
        new_run = previous is None or previous.get("run_id") != run.get("run_id")
        if new_run and previous is not None:
            self._close_practice()
        self.run = run
        self._match_source = source
        if source == "manual":
            self._manual_run_id = str(run.get("run_id") or "")
        elif source == "auto":
            self._manual_run_id = ""
        if new_run:
            ui = read_ui_t(self.settings, run["run_id"])
            self.t = float(ui.get("t") or 0.0)
            self._time_dirty = False
            self.time_var.set(format_timestamp(self.t))
        else:
            ui = read_ui_t(self.settings, run["run_id"])
        title = desktop_theme.brief(str(run.get("title") or run["run_id"]), 34)
        live = str(ui.get("source") or "") == "player" and bool(ui.get("fresh"))
        if source == "manual":
            self.target_var.set(f"已换到：{title}")
            self.meta_var.set(
                f"当前 {format_timestamp(self.t)} · 手动选课（右上角「换课」可改回自动）"
            )
            self.status_var.set("已换到这一节。直接问，或者点「这一段没懂」。")
        elif source == "recent":
            self.target_var.set(f"先陪你上：{title}")
            self.meta_var.set(
                f"当前 {format_timestamp(self.t)} · 最近这节 · 没识别到视频窗口也能问"
            )
            self.status_var.set("没识别到具体的视频窗口，先接上最近这节；右上角可以换课。")
        else:
            self.target_var.set(f"已接入：{title}")
            live_reason = str(run.get("match_reason") or "").strip()
            live_suffix = f" · {live_reason}" if live_reason else ""
            if live:
                self.meta_var.set(
                    f"当前 {format_timestamp(self.t)} · 正在跟播{live_suffix}"
                )
                self.status_var.set("已接上，正在跟着播放器走。直接问，或者点「这一段没懂」。")
            else:
                self.meta_var.set(
                    f"当前 {format_timestamp(self.t)} · 上次定位{live_suffix}"
                )
                self.status_var.set("已接上笔记；没跟上播放器的话，可以在上面改时间。")
        self.dot.configure(fg=desktop_theme.TEAL)
        self._set_orb_status(desktop_theme.TEAL if live else desktop_theme.ACCENT)
        self.help_btn.configure(state="normal", text="这一段没懂 · 用大白话讲")
        self.open_btn.configure(state="normal")
        self.switch_btn.configure(state="normal")
        self.send_btn.configure(state="normal")
        for btn in getattr(self, "quick_btns", []):
            btn.configure(state="normal")
        self._refresh_exercises()
        self._hide_build()
        self._render_conversation()

    def _show_run_menu(self) -> None:
        runs = load_runs(self.settings)
        if not runs:
            self.status_var.set("还没有可切换的课程笔记；点「打开网页」先导入或生成一节课。")
            return
        menu = self.tk.Menu(self.root, tearoff=0, font=desktop_theme.font(9))
        auto_mark = "● " if self._match_source != "manual" else "   "
        menu.add_command(
            label=f"{auto_mark}自动跟随当前视频",
            command=self._use_auto_match,
        )
        menu.add_separator()
        for item in runs:
            r = dict(item)
            mark = "● " if str(r.get("run_id")) == str(self._manual_run_id) else "   "
            title = desktop_theme.brief(str(r.get("title") or r.get("run_id")), 30)
            menu.add_command(
                label=f"{mark}{title}",
                command=lambda value=r: self._select_run(dict(value), source="manual"),
            )
        menu.add_separator()
        menu.add_command(label="打开课伴网页", command=self._on_open)
        try:
            x = self.switch_btn.winfo_rootx()
            y = self.switch_btn.winfo_rooty() + self.switch_btn.winfo_height()
            menu.tk_popup(x, y)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _use_auto_match(self) -> None:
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
        else:
            self._clear_run()

    def _mark_time_edit(self, _event=None) -> None:
        self._time_dirty = True

    def _refresh_playhead(self) -> None:
        if not self.run:
            return
        try:
            if self.time_entry.focus_get() == self.time_entry or self._time_dirty:
                return
            ui = read_ui_t(self.settings, self.run["run_id"])
            value = float(ui.get("t") or 0.0)
            if abs(value - self.t) < 0.15 and str(ui.get("source") or "") != "player":
                return
            self.t = value
            self.time_var.set(format_timestamp(value))
            if self._match_source == "auto" and str(ui.get("source") or "") == "player" and ui.get("fresh"):
                live_reason = str(self.run.get("match_reason") or "").strip()
                live_suffix = f" · {live_reason}" if live_reason else ""
                self.meta_var.set(
                    f"当前 {format_timestamp(value)} · 正在跟播{live_suffix}"
                )
                self._set_orb_status(desktop_theme.TEAL)
        except Exception:
            pass

    def _show_build(self) -> None:
        if not self.build_btn.winfo_manager():
            self.build_btn.pack(side="left", padx=(6, 0))

    def _hide_build(self) -> None:
        if self.build_btn.winfo_manager():
            self.build_btn.pack_forget()

    def _clear_run(self) -> None:
        if self.pending_job:
            return
        self.run = None
        self._match_source = ""
        self._manual_run_id = ""
        self._foreground_matched = False
        self._close_practice()
        self.exercises = []
        url = str(self.snapshot.get("url") or "")
        self.target_var.set("还没有可用的课程笔记")
        self.meta_var.set("点右上角「打开网页」导入或生成一节课，回来后我就能陪你问。")
        self.dot.configure(fg=desktop_theme.WARN)
        self._set_orb_status(desktop_theme.WARN)
        self._set_mascot_state("idle")
        self.help_btn.configure(state="normal", text="这一段没懂 · 用大白话讲")
        self.open_btn.configure(state="normal")
        self.switch_btn.configure(state="normal")
        self.send_btn.configure(state="normal")
        for btn in getattr(self, "quick_btns", []):
            btn.configure(state="normal")
        self.practice_btn.configure(state="disabled", text="这节课暂无练习")
        if is_video_url(url):
            self._show_build()
            self.status_var.set("这个视频还没建笔记；点下面「为这个视频建笔记」。")
        else:
            self._hide_build()
            self.status_var.set("还没有课程笔记；点右上角「打开网页」先导入一节课。")
        self._render_conversation()

    def _refresh_pending(self) -> None:
        if not self.pending_job:
            return
        run_id = str(self.pending_job.get("run_id") or "")
        if not run_id:
            self.pending_job = None
            return
        timeline = self.settings.data_dir / "videos" / run_id / "timeline.json"
        if timeline.exists():
            for run in load_runs(self.settings):
                if run["run_id"] == run_id:
                    self.pending_job = None
                    self._foreground_matched = False
                    self._select_run(run, source="recent")
                    self._set_mascot_state("happy", hold_ms=1200)
                    self.status_var.set("笔记建好了，已经接上。")
                    return
        try:
            from . import runner

            status = runner.job_status(self.settings, run_id)
            if status.get("status") == "failed":
                self.pending_job = None
                self.status_var.set(
                    f"建笔记失败：{desktop_theme.brief(str(status.get('state', {}).get('error') or '看日志'), 80)}"
                )
        except Exception:
            pass

    def _write_state(self) -> None:
        orb_pos = {}
        if self.orb is not None and self.orb.winfo_exists():
            try:
                orb_pos = {"x": self.orb.winfo_x(), "y": self.orb.winfo_y()}
            except Exception:
                orb_pos = {}
        payload = {
            "ts": time.time(),
            "updated_at": _now(),
            "pid": os.getpid(),
            "hotkey": self.hotkey_spec,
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
            "status": self.status_var.get(),
            "last_answer": desktop_theme.brief(self._last_answer, 600),
            "hotkey_error": getattr(self.hotkey, "error", ""),
            "panel_open": self._panel_is_visible(),
            "orb": bool(self.orb is not None and self.orb.winfo_exists()),
            "orb_pos": orb_pos,
        }
        write_desktop_state(self.settings, payload)

    # -- conversation ---------------------------------------------------

    def _chat(self, run_id: str) -> list[dict[str, Any]]:
        conversations = getattr(self, "conversations", None)
        if conversations is None:
            conversations = {}
            self.conversations = conversations
        return conversations.setdefault(run_id, [])

    def _clear_answer(self) -> None:
        self.answer.configure(state="normal")
        self.answer.delete("1.0", "end")
        self._answer_links = []

    def _insert_answer_body(self, text: str, run_id: str, tag: str = "body") -> None:
        pattern = re.compile(r"\[(?:跳到\s*)?(\d{1,2}:\d{2}(?::\d{2})?)\]")
        pos = 0
        for match in pattern.finditer(text or ""):
            start, end = match.span()
            if start > pos:
                self.answer.insert("end", text[pos:start], tag)
            tag_name = f"ts_{len(self._answer_links)}"
            seconds = parse_timestamp(match.group(1))
            self._answer_links.append((tag_name, float(seconds)))
            self.answer.insert("end", match.group(0), (tag, "ts", tag_name))
            self.answer.tag_bind(tag_name, "<Button-1>", lambda _e, rid=run_id, sec=float(seconds): self._open_at(rid, sec))
            pos = end
        if pos < len(text or ""):
            self.answer.insert("end", text[pos:], tag)

    def _render_conversation(self, pending: str = "") -> None:
        if not hasattr(self, "answer"):
            return
        self._clear_answer()
        run = getattr(self, "run", None)
        if not run:
            self.answer.insert(
                "end",
                "把鼠标停在正在看的视频上，点我或者按 Ctrl+Alt+C。\n"
                "我会自己认出当前视频和播放位置；哪里没懂，直接问。",
                "sys",
            )
        else:
            chat = self._chat(str(run["run_id"]))
            if not chat:
                title = desktop_theme.brief(str(run.get("title") or "这节课"), 40)
                self.answer.insert(
                    "end",
                    f"已接上《{title}》。\n"
                    "看到不懂的地方，点上面按钮、打一句，或按「语音」直接说。我不看整节课，只看你当前这一段字幕。",
                    "sys",
                )
            for message in chat[-24:]:
                role = str(message.get("role") or "")
                content = str(message.get("content") or "")
                if role == "user":
                    stamp = message.get("t")
                    label = "你"
                    if isinstance(stamp, (int, float)):
                        label += f" · {format_timestamp(float(stamp))}"
                    self.answer.insert("end", label + "\n", "user_label")
                    self._insert_answer_body(content, str(run["run_id"]))
                    self.answer.insert("end", "\n")
                else:
                    self.answer.insert("end", "课伴\n", "assistant_label")
                    tag = "error" if message.get("error") else "body"
                    if tag == "body":
                        self._insert_answer_body(content, str(run["run_id"]))
                    else:
                        self.answer.insert("end", content, tag)
                    self.answer.insert("end", "\n")
            if pending:
                self.answer.insert("end", "课伴\n", "assistant_label")
                self.answer.insert("end", pending + "\n", "sys")
        self.answer.configure(state="disabled")
        try:
            self.answer.see("end")
        except Exception:
            pass

    def _set_answer(self, text: str) -> None:
        """Compatibility helper: replace the transcript with one plain note."""
        if not hasattr(self, "answer"):
            return
        self.answer.configure(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.insert("1.0", text or "")
        self.answer.configure(state="disabled")

    def _open_at(self, run_id: str, seconds: float) -> None:
        webbrowser.open(f"http://127.0.0.1:8501/?run={run_id}&t={int(max(0.0, seconds))}")

    # -- actions --------------------------------------------------------

    def _apply_time(self) -> None:
        raw = self.time_var.get().strip()
        if not re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d+)?", raw or ""):
            self.status_var.set("时间格式不对，用 02:10 或 130。")
            return
        value = parse_timestamp(raw)
        if not self.run:
            self.status_var.set("还没有接上课程；先点右上角「打开网页」导入一节课。")
            return
        self.t = max(0.0, float(value))
        self._time_dirty = False
        if float(self.run.get("duration") or 0) > 0:
            self.t = min(self.t, float(self.run["duration"]))
        self.time_var.set(format_timestamp(self.t))
        write_ui_t(self.settings, self.run["run_id"], self.t, source="ui")
        self.meta_var.set(f"当前 {format_timestamp(self.t)} · 手动定位")
        self.status_var.set(f"已定位到 {format_timestamp(self.t)}。")

    def _on_help(self) -> None:
        from .tutor import DEFAULT_ASK

        self._ask(DEFAULT_ASK, at_t=self.t)

    def _on_send(self) -> None:
        question = self.question_text()
        if not question:
            self.status_var.set("先写一句想问什么，或者点「这一段没懂」。")
            return
        self._clear_question()
        self._ask(question, at_t=self.t)

    def _set_answer_busy(self, busy: bool) -> None:
        self._answer_busy = busy
        state = "disabled" if busy else "normal"
        self.help_btn.configure(
            state=state,
            text="课伴正在看这一段…" if busy else "这一段没懂 · 用大白话讲",
        )
        self.send_btn.configure(state=state)
        for btn in getattr(self, "quick_btns", []):
            btn.configure(state=state)
        if not getattr(self, "recorder", None):
            self.voice_btn.configure(state=state)

    def _ask(self, question: str, *, at_t: float | None = None) -> None:
        if not self.run:
            self.status_var.set("还没有可用的课程笔记；先点右上角「打开网页」导入或生成一节课。")
            return
        if getattr(self, "_answer_busy", False):
            self.status_var.set("课伴还在看上一题，等它说完…")
            return
        if at_t is not None:
            self.t = max(0.0, float(at_t))
            self._time_dirty = False
            self.time_var.set(format_timestamp(self.t))
        elif getattr(self, "_time_dirty", False):
            self._apply_time()
        question = (question or "").strip()
        if not question:
            from .tutor import DEFAULT_ASK

            question = DEFAULT_ASK
        run = dict(self.run)
        t = float(self.t)
        history = list(self._chat(run["run_id"]))
        self._chat(run["run_id"]).append({"role": "user", "content": question, "t": t})
        self._set_answer_busy(True)
        self._set_mascot_state("think")
        self.status_var.set(f"正在看 {format_timestamp(t)} 附近的字幕和笔记…")
        self._render_conversation(pending="课伴正在看字幕和笔记…")
        threading.Thread(
            target=self._explain_worker,
            args=(run, t, question, history),
            daemon=True,
        ).start()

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
        self.queue.put(("answer", result))

    def _on_answer(self, result: dict[str, Any]) -> None:
        self._set_answer_busy(False)
        run_id = str(result.get("run_id") or "")
        current = bool(self.run and self.run.get("run_id") == run_id)
        if result.get("ok"):
            answer = str(result.get("answer") or "").strip()
            self._chat(run_id).append({"role": "assistant", "content": answer})
            self._last_answer = answer
            self._set_mascot_state("happy", hold_ms=1400)
            if current:
                segment = result.get("segment") or {}
                self._render_conversation()
                if segment.get("start"):
                    self.status_var.set(f"答好了 · 看了字幕 {segment.get('start')}–{segment.get('end')}")
                else:
                    self.status_var.set("答好了。")
            self._write_state()
            return
        self._set_mascot_state("idle")
        error = desktop_theme.brief(str(result.get("error") or "未知错误"), 200)
        self._chat(run_id).append(
            {"role": "assistant", "content": f"课伴暂时没回应：{error}", "error": True}
        )
        if current:
            self._render_conversation()
        self.status_var.set(f"没解释成：{desktop_theme.brief(error, 90)}")
        self._write_state()

    # -- voice ----------------------------------------------------------

    def _reset_voice_button(self) -> None:
        if hasattr(self, "voice_btn"):
            self.voice_btn.configure(
                text="语音",
                state="normal",
                bg=desktop_theme.CARD,
                fg=desktop_theme.INK,
                activebackground=desktop_theme.ACCENT_SOFT,
                activeforeground=desktop_theme.ACCENT,
            )

    def _on_voice(self) -> None:
        if not self.run:
            self.status_var.set("还没有可用的课程笔记；先点右上角「打开网页」导入一节课，再用语音问我。")
            return
        recorder = getattr(self, "recorder", None)
        if recorder is not None:
            self.voice_btn.configure(state="disabled", text="识别中…")
            audio, error = recorder.stop()
            self.recorder = None
            run = dict(self.run)
            t = float(self.t)
            if error:
                self._reset_voice_button()
                self._set_mascot_state("idle")
                self.status_var.set(f"没录上音：{error}")
                return
            if getattr(audio, "size", 0) == 0:
                self._reset_voice_button()
                self._set_mascot_state("idle")
                self.status_var.set("没录到声音，再试一次。")
                return
            self._set_mascot_state("think")
            self.status_var.set("正在把你说的话转成文字…")
            threading.Thread(target=self._voice_worker, args=(run, t, audio), daemon=True).start()
            return
        try:
            from .desktop_voice import MicRecorder

            recorder = MicRecorder()
            recorder.start()
            self.recorder = recorder
            self.voice_btn.configure(
                text="停止并发送",
                state="normal",
                bg=desktop_theme.ACCENT,
                fg="#fffdf8",
                activebackground=desktop_theme.ACCENT_DARK,
                activeforeground="#fffdf8",
            )
            self._set_mascot_state("listen")
            self.status_var.set("正在听你说… 说完再点一次「停止并发送」。")
            self.root.after(700, self._check_voice_ready)
        except Exception as exc:
            self.recorder = None
            self._reset_voice_button()
            self._set_mascot_state("idle")
            self.status_var.set(f"语音打不开：{type(exc).__name__}: {exc}")

    def _check_voice_ready(self) -> None:
        if getattr(self, "_closed", False):
            return
        recorder = getattr(self, "recorder", None)
        if recorder is None:
            return
        if recorder.error and not recorder.busy():
            self.recorder = None
            self._reset_voice_button()
            self._set_mascot_state("idle")
            self.status_var.set(f"没录上音：{recorder.error}")

    def _voice_worker(self, run: dict[str, Any], t: float, audio: Any) -> None:
        try:
            from .desktop_voice import transcribe_recording

            text = transcribe_recording(audio, self.settings)
            if text.strip():
                self.queue.put(("voice_text", {"run_id": run["run_id"], "t": t, "text": text.strip()}))
            else:
                self.queue.put(("voice_error", "没听清，再说一次试试。"))
        except Exception as exc:
            self.queue.put(("voice_error", f"语音转文字失败：{type(exc).__name__}: {exc}"))

    def _on_voice_text(self, payload: dict[str, Any]) -> None:
        self._reset_voice_button()
        text = str(payload.get("text") or "").strip()
        if not text:
            self._set_mascot_state("idle")
            self.status_var.set("没听清，再说一次试试。")
            return
        if not self.run or str(payload.get("run_id") or "") != self.run.get("run_id"):
            self._set_mascot_state("idle")
            self.status_var.set(f"听到：「{desktop_theme.brief(text, 40)}」——但已经换了一节课。")
            return
        self.t = float(payload.get("t") or self.t)
        self.time_var.set(format_timestamp(self.t))
        self.status_var.set(f"听到了：「{desktop_theme.brief(text, 40)}」")
        self._ask(text, at_t=self.t)

    # -- open / build / practice ---------------------------------------

    def _on_open(self) -> None:
        if self.run:
            webbrowser.open(f"http://127.0.0.1:8501/?run={self.run['run_id']}&t={int(self.t)}")
        else:
            webbrowser.open("http://127.0.0.1:8501/")

    def _on_build(self) -> None:
        url = str(self.snapshot.get("url") or "")
        if not is_video_url(url):
            self.status_var.set("当前窗口不是可识别的视频页。")
            return
        try:
            from . import runner

            job = runner.start_job(self.settings, url)
        except Exception as exc:
            self.status_var.set(f"启动失败：{type(exc).__name__}: {exc}")
            return
        self.pending_job = job
        self._hide_build()
        self._set_mascot_state("think")
        self.target_var.set("正在为当前视频建笔记…")
        self.meta_var.set(f"{job['run_id']} · 后台处理中")
        self.dot.configure(fg=desktop_theme.WARN)
        self._set_orb_status(desktop_theme.WARN)
        self.status_var.set("建好后会自动接上；可以先继续看视频。")

    def _on_practice(self) -> None:
        if not self.run:
            self.status_var.set("还没有接上课程；先点右上角「打开网页」导入一节课，再练这一节。")
            return
        if not self.exercises:
            self.status_var.set("这节课的笔记里没有可提交的练习。")
            return
        if self.practice_window is not None and self.practice_window.alive():
            self.practice_window.focus()
            return
        try:
            self.practice_window = PracticeWindow(
                self.root,
                settings=self.settings,
                run=dict(self.run),
                exercises=list(self.exercises),
                on_done=self._on_practice_done,
            )
        except Exception as exc:
            self.status_var.set(f"练习窗打不开：{type(exc).__name__}: {exc}")
            return
        self.status_var.set(f"练习窗已打开：{len(self.exercises)} 道题，改完点「提交批改」。")

    def _on_practice_done(self, result: dict[str, Any]) -> None:
        headline, _color = describe_result(result)
        self.status_var.set(f"练习：{headline}")
        if result.get("ok") and result.get("correct"):
            self._set_mascot_state("happy", hold_ms=1200)

    def _close_practice(self) -> None:
        if self.practice_window is not None:
            try:
                self.practice_window.close()
            except Exception:
                pass
            self.practice_window = None

    # -- lifecycle ------------------------------------------------------

    def _panel_is_visible(self) -> bool:
        # ``overrideredirect`` windows on Windows can keep reporting state()
        # == "normal" after withdraw(), which made the ball believe the panel
        # was already open and hide it on every click. Track our own flag.
        return bool(getattr(self, "_panel_shown", False))

    def show_panel(self) -> None:
        self._place_window()
        self._panel_shown = True
        self._hide_orb_tip()
        self.root.deiconify()
        self.root.update_idletasks()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.focus_force()
        except Exception:
            pass
        self._refresh_once()
        if not self.run:
            self.status_var.set("已呼出。点「打开网页」先导入一节课，我就能陪你问。")
        try:
            self._write_state()
        except Exception:
            pass

    def hide(self) -> None:
        self._panel_shown = False
        self._hide_orb_tip()
        if self.orb_mascot is not None:
            try:
                self.orb_mascot.set_state("idle")
            except Exception:
                pass
        self.root.withdraw()
        try:
            self._write_state()
        except Exception:
            pass

    def toggle(self) -> None:
        if self._panel_is_visible():
            self.hide()
        else:
            if self.orb_mascot is not None:
                self.orb_mascot.set_state("happy", hold_ms=500)
            self.show_panel()

    def _refresh_once(self) -> None:
        try:
            snap = capture_foreground()
            self._apply_foreground(snap)
        except Exception:
            pass

    def quit_app(self) -> None:
        try:
            self._hide_orb_tip()
        except Exception:
            pass
        self.destroy()
        if self._owns_root:
            try:
                self.root.quit()
            except Exception:
                pass

    def destroy(self) -> None:
        self._closed = True
        for job in (self._refresh_job, self._queue_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self._refresh_job = None
        self._queue_job = None
        for name in ("header_mascot", "orb_mascot"):
            animator = getattr(self, name, None)
            if animator is not None:
                try:
                    animator.stop()
                except Exception:
                    pass
        self._hide_orb_tip()
        self._close_practice()
        try:
            if self._owns_root:
                self.root.destroy()
            else:
                for widget in (
                    getattr(self, "header", None),
                    getattr(self, "body", None),
                    getattr(self, "orb", None),
                ):
                    if widget is not None and widget.winfo_exists():
                        widget.destroy()
        except Exception:
            pass

    def run_loop(self) -> None:
        self.root.mainloop()


def run_desktop(settings: Settings, *, hotkey: str = "ctrl+alt+c", hidden: bool = False) -> int:
    if os.name != "nt":
        print("desktop assistant is Windows-only for now.")
        return 2
    desktop_theme.enable_dpi_awareness()
    try:
        app = FloatingAssistant(settings, hotkey=hotkey, hidden=hidden)
    except Exception as exc:
        print(f"DESKTOP FAILED: {type(exc).__name__}: {exc}")
        return 1
    try:
        app.run_loop()
    except KeyboardInterrupt:
        pass
    return 0