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
import difflib
import os
import queue
import re
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:  # Windows-only; the rest of the module stays importable elsewhere.
    from ctypes import wintypes
except ImportError:  # pragma: no cover - non-Windows
    wintypes = None  # type: ignore[assignment]

from .config import Settings
from .desktop_practice import PracticeWindow, describe_result, load_run_exercises
from .utils import atomic_write_json, format_timestamp, parse_timestamp, read_json, truncate_text

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

HOTKEY_ID = 0xCA11
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

BROWSER_PROCESSES = {
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
}
VIDEO_PLAYER_PROCESSES = {
    "vlc.exe",
    "potplayermini64.exe",
    "potplayermini.exe",
    "mpc-hc64.exe",
    "mpc-hc.exe",
    "mpv.exe",
    "wmplayer.exe",
    "moviesandtv.exe",
    "video.ui.exe",
}
BROWSER_SUFFIX = re.compile(
    r"\s+[-–—|]\s*(Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Opera|Vivaldi|Arc|Bilibili|哔哩哔哩|哔哩哔哩弹幕视频网|YouTube)\s*$",
    re.IGNORECASE,
)
VIDEO_URL_HOSTS = (
    "bilibili.com",
    "b23.tv",
    "youtube.com",
    "youtu.be",
    "vimeo.com",
    "douyin.com",
    "ixigua.com",
)
BVID_RE = re.compile(r"\bBV[0-9A-Za-z]{10}\b")
PUNCT_RE = re.compile(r"[\s\-—_|·:：,，.。!！?？()（）\[\]【】<>《》\"'“”‘’/\\]+")


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def strip_browser_suffix(title: str) -> str:
    text = (title or "").strip()
    for _ in range(3):
        new = BROWSER_SUFFIX.sub("", text).strip()
        if new == text:
            break
        text = new
    return text


def normalize(text: str) -> str:
    return PUNCT_RE.sub("", strip_browser_suffix(text).lower())


def bvid_in(text: str) -> str:
    match = BVID_RE.search(text or "")
    return match.group(0) if match else ""


def is_video_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return any(host == item or host.endswith(f".{item}") for item in VIDEO_URL_HOSTS)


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


def _title_score(snapshot_title: str, run_title: str) -> float:
    left = normalize(snapshot_title)
    right = normalize(run_title)
    if not left or not right or len(left) < 3 or len(right) < 3:
        return 0.0
    if right in left or left in right:
        return 60.0
    ratio = difflib.SequenceMatcher(None, left, right).ratio()
    if ratio >= 0.62:
        return 45.0 + ratio * 10
    if ratio >= 0.45:
        return ratio * 35.0
    return 0.0


# ---------------------------------------------------------------------------
# Runs and playhead
# ---------------------------------------------------------------------------


def load_runs(settings: Settings) -> list[dict[str, Any]]:
    """Read completed video runs; newest first. Never raises on a bad run."""
    root = settings.data_dir / "videos"
    if not root.exists():
        return []
    runs: list[dict[str, Any]] = []
    for path in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_dir() or ".bak-" in path.name:
            continue
        timeline = read_json(path / "timeline.json", {}) or {}
        if not isinstance(timeline, dict) or not timeline:
            continue
        state = read_json(path / "run.json", {}) or {}
        runs.append(
            {
                "run_id": path.name,
                "work_dir": str(path),
                "title": str(timeline.get("title") or state.get("source") or path.name),
                "source_url": str(timeline.get("source_url") or ""),
                "bvid": str(timeline.get("bvid") or ""),
                "video_id": str(timeline.get("video_id") or ""),
                "local_video": str(timeline.get("local_video") or ""),
                "duration": _as_float(timeline.get("duration"), 0.0),
                "status": str(state.get("status") or ""),
                "note": str(path / "note.md") if (path / "note.md").exists() else "",
                "modified": path.stat().st_mtime,
            }
        )
    return runs


def match_run(settings: Settings, snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """Pick the most likely run for the foreground window.

    The score is deliberately explicit so the UI can say *why* it attached:
    BVID beats URL, URL beats title, title beats a local filename.
    """
    if not snapshot:
        return None
    url = str(snapshot.get("url") or "")
    title = str(snapshot.get("title") or "")
    process = str(snapshot.get("process") or "").lower()
    url_bvid = bvid_in(url).lower()
    title_bvid = bvid_in(title).lower()
    best: dict[str, Any] | None = None
    best_score = 0.0

    for run in load_runs(settings):
        score = 0.0
        reason = ""
        run_bvid = str(run.get("bvid") or "").lower()
        run_url = str(run.get("source_url") or "")
        run_title = str(run.get("title") or "")
        local_stem = normalize(Path(str(run.get("local_video") or "")).stem)

        if url_bvid and run_bvid and url_bvid == run_bvid:
            score += 120.0
            reason = "BVID"
        if title_bvid and run_bvid and title_bvid == run_bvid:
            score += 90.0
            reason = reason or "标题里的 BVID"
        if run_url and url:
            norm_url = normalize(url)
            norm_run_url = normalize(run_url)
            if norm_run_url and (norm_url == norm_run_url or norm_run_url in norm_url):
                score += 80.0
                reason = reason or "链接"
            elif run_bvid and run_bvid in normalize(url):
                score += 60.0
                reason = reason or "链接里的 BV"
        score += _title_score(title, run_title)
        if score and not reason:
            reason = "窗口标题"
        if local_stem and len(local_stem) >= 4 and local_stem in normalize(title):
            score += 55.0
            reason = reason or "本地文件名"
        if process in VIDEO_PLAYER_PROCESSES and score:
            score += 8.0

        if score > best_score:
            best_score = score
            best = dict(run, match_score=round(score, 1), match_reason=reason or "窗口标题")

    # A generic title like "哔哩哔哩" must not attach to every run.
    if best is None or best_score < 50:
        return None
    return best


def ui_state_path(settings: Settings, run_id: str) -> Path:
    return settings.data_dir / "videos" / run_id / "ui_state.json"


def read_ui_t(settings: Settings, run_id: str) -> dict[str, Any]:
    """Last timestamp written by the player or the UI, with a section fallback."""
    path = ui_state_path(settings, run_id)
    state = read_json(path, {}) or {}
    t = _as_float(state.get("t"), -1.0)
    updated = str(state.get("updated_at") or "")
    source = str(state.get("source") or "ui") if state else "section"
    playing = bool(state.get("playing", False)) if state else False
    fresh = False
    if source == "player" and updated:
        try:
            fresh = (datetime.now() - datetime.fromisoformat(updated)).total_seconds() < 20.0
        except ValueError:
            fresh = False
    if t < 0:
        timeline = read_json(settings.data_dir / "videos" / run_id / "timeline.json", {}) or {}
        sections = timeline.get("sections") if isinstance(timeline, dict) else []
        if isinstance(sections, list) and sections:
            t = _as_float(sections[0].get("start"), 0.0)
        else:
            t = 0.0
    return {
        "t": max(0.0, t),
        "updated_at": updated,
        "source": source,
        "playing": playing,
        "fresh": fresh,
    }


def write_ui_t(settings: Settings, run_id: str, t: float, *, source: str = "ui", playing: bool = False) -> None:
    if not run_id:
        return
    path = ui_state_path(settings, run_id)
    if not path.parent.exists():
        return
    atomic_write_json(
        path,
        {
            "run_id": run_id,
            "t": round(float(t), 3),
            "updated_at": _now(),
            "source": str(source or "ui"),
            "playing": bool(playing),
        },
    )


# ---------------------------------------------------------------------------
# Desktop state (read by Streamlit, written by the helper)
# ---------------------------------------------------------------------------


def desktop_state_path(settings: Settings) -> Path:
    return settings.data_dir / "desktop_state.json"


def read_desktop_state(settings: Settings) -> dict[str, Any]:
    state = read_json(desktop_state_path(settings), {}) or {}
    return state if isinstance(state, dict) else {}


def write_desktop_state(settings: Settings, payload: dict[str, Any]) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(desktop_state_path(settings), payload)


# ---------------------------------------------------------------------------
# Windows foreground detection
# ---------------------------------------------------------------------------


def _window_title(hwnd: int) -> str:
    if os.name != "nt" or not hwnd:
        return ""
    user32 = ctypes.windll.user32
    user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    length = int(user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd)))
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, length + 1)
    return buf.value.strip()


def _process_name(pid: int) -> str:
    if os.name != "nt" or not pid:
        return ""
    kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name.lower()
        return ""
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def _browser_url(hwnd: int, process: str) -> str:
    """Read the address bar through UI Automation when available.

    This is intentionally optional. Window titles are enough to attach to a
    local video or a B站 page whose title matches a run; the address bar makes
    it precise. ``uiautomation`` is Windows-only, so importing it here keeps the
    rest of the app portable.
    """
    if os.name != "nt" or process not in BROWSER_PROCESSES or not hwnd:
        return ""
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return ""

    try:
        root = auto.ControlFromHandle(hwnd)
        if not root:
            return ""
        queue_nodes: list[tuple[Any, int]] = [(root, 0)]
        edits: list[Any] = []
        seen = 0
        while queue_nodes and seen < 250:
            node, depth = queue_nodes.pop(0)
            seen += 1
            if depth > 7:
                continue
            try:
                children = node.GetChildren()
            except Exception:
                continue
            for child in children:
                try:
                    if child.ControlType == auto.ControlType.EditControl:
                        edits.append(child)
                except Exception:
                    pass
                queue_nodes.append((child, depth + 1))
        candidates: list[tuple[str, str]] = []
        for edit in edits:
            try:
                name = str(edit.Name or "").lower()
            except Exception:
                name = ""
            value = ""
            try:
                value = str(edit.GetValuePattern().Value or "").strip()
            except Exception:
                value = ""
            if not value:
                continue
            if value.startswith(("http://", "https://")):
                candidates.append((name, value))
            elif any(token in name for token in ("address", "地址", "搜索或输入网址", "search or enter")):
                candidates.append((name, f"https://{value}"))
        # Prefer the control whose accessible name says "address". A page can
        # contain an editable field whose value happens to start with https;
        # taking the first such value would attach the note to the wrong tab.
        for name, value in candidates:
            if any(token in name for token in ("address", "地址", "搜索或输入网址", "search or enter")):
                return value
        for _name, value in candidates:
            return value
    except Exception:
        return ""
    return ""


def capture_foreground(*, read_url: bool = True) -> dict[str, Any]:
    """Snapshot the current foreground window without changing focus."""
    snapshot: dict[str, Any] = {
        "title": "",
        "process": "",
        "url": "",
        "hwnd": 0,
        "ts": time.time(),
    }
    if os.name != "nt":
        return snapshot
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return snapshot
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    process = _process_name(int(pid.value))
    title = _window_title(hwnd)
    if not title:
        # Some Chromium/Edge foreground handles are child windows with no text.
        # Climb to the top-level window before giving up on the title.
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.GetAncestor.restype = ctypes.c_void_p
        root = int(user32.GetAncestor(ctypes.c_void_p(hwnd), 2) or 0)  # GA_ROOT
        if root and root != hwnd:
            root_title = _window_title(root)
            if root_title:
                hwnd = root
                title = root_title
    snapshot.update(
        {
            "title": title,
            "process": process,
            "hwnd": hwnd,
            "url": _browser_url(hwnd, process) if read_url else "",
        }
    )
    return snapshot


# ---------------------------------------------------------------------------
# Global hotkey
# ---------------------------------------------------------------------------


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
# Floating window
# ---------------------------------------------------------------------------


class FloatingAssistant:
    """Small always-on-top window. All Tk work stays on the main thread."""

    def __init__(
        self,
        settings: Settings,
        *,
        hotkey: str | None = "ctrl+alt+c",
        hidden: bool = False,
        root: Any = None,
    ) -> None:
        """``root`` lets a caller (tests, future multi-window host) supply the Tk
        root; otherwise this assistant creates and owns its own. ``hotkey=None``
        skips the global hotkey listener."""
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

        if root is None:
            self.root = tk.Tk()
            self.root.title("课伴")
            self.root.overrideredirect(True)
            self.root.attributes("-topmost", True)
            self.root.attributes("-alpha", 1.0)
            self.root.configure(bg="#f6f2e9")
            self.root.protocol("WM_DELETE_WINDOW", self.hide)
        else:
            self.root = root

        self._build()
        self._place_window()
        if hidden:
            self.root.withdraw()

        self.hotkey: HotkeyListener | None = None
        if hotkey:
            self.hotkey = HotkeyListener(lambda: self.queue.put("toggle"), hotkey)
            self.hotkey.start()
        self._refresh_job = self.root.after(400, self._refresh)
        self._queue_job = self.root.after(120, self._poll_queue)

    # -- layout ---------------------------------------------------------

    def _build(self) -> None:
        """Assemble the window from regions; the call order is the pack order."""
        tk = self.tk
        self._build_header(tk)
        body = tk.Frame(self.root, bg="#f6f2e9", padx=12, pady=9)
        body.pack(fill="both", expand=True)
        self.body = body
        self._build_target(body)
        self._build_time_row(body)
        self._build_question(body)
        self._build_buttons(body)
        self._build_answer(body)
        self._build_status(body)

    def _build_header(self, tk) -> None:
        self.header = tk.Frame(self.root, bg="#18201e", height=38)
        self.header.pack(fill="x")
        self.header.pack_propagate(False)
        self.title = tk.Label(
            self.header,
            text="课伴",
            bg="#18201e",
            fg="#fffdf7",
            font=("Microsoft YaHei UI", 11, "bold"),
            anchor="w",
            padx=12,
        )
        self.title.pack(side="left", fill="y")
        self.dot = tk.Label(self.header, text="●", bg="#18201e", fg="#8a938d", font=("Microsoft YaHei UI", 9))
        self.dot.pack(side="left", padx=(0, 4))
        self.close = tk.Label(
            self.header,
            text="×",
            bg="#18201e",
            fg="#d9d2c5",
            font=("Microsoft YaHei UI", 15),
            padx=10,
            cursor="hand2",
        )
        self.close.pack(side="right", fill="y")
        self.close.bind("<Button-1>", lambda _event: self.hide())
        for widget in (self.header, self.title, self.dot):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

    def _build_target(self, body) -> None:
        tk = self.tk
        self.target_var = tk.StringVar(value="正在识别当前窗口…")
        self.target = tk.Label(
            body,
            textvariable=self.target_var,
            bg="#f6f2e9",
            fg="#18201e",
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="w",
            justify="left",
            wraplength=340,
        )
        self.target.pack(fill="x")

        self.meta_var = tk.StringVar(value="")
        self.meta = tk.Label(
            body,
            textvariable=self.meta_var,
            bg="#f6f2e9",
            fg="#6d7771",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=340,
        )
        self.meta.pack(fill="x", pady=(2, 6))

    def _build_time_row(self, body) -> None:
        tk = self.tk
        time_row = tk.Frame(body, bg="#f6f2e9")
        time_row.pack(fill="x", pady=(0, 6))
        tk.Label(
            time_row,
            text="定位",
            bg="#f6f2e9",
            fg="#6d7771",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left")
        self.time_var = tk.StringVar(value="00:00")
        self.time_entry = tk.Entry(
            time_row,
            textvariable=self.time_var,
            width=8,
            font=("Consolas", 10),
            relief="flat",
            bg="#fffdf7",
            fg="#18201e",
            insertbackground="#18201e",
        )
        self.time_entry.pack(side="left", padx=(6, 4), ipady=3)
        self.time_entry.bind("<KeyRelease>", self._mark_time_edit)
        self.time_entry.bind("<Button-1>", self._mark_time_edit)
        tk.Button(
            time_row,
            text="跳到这一秒",
            command=self._apply_time,
            relief="flat",
            bg="#e8e1d3",
            fg="#18201e",
            font=("Microsoft YaHei UI", 8),
            padx=6,
            cursor="hand2",
        ).pack(side="left")

    def _build_question(self, body) -> None:
        tk = self.tk
        self.question_var = tk.StringVar()
        self.question = tk.Entry(
            body,
            textvariable=self.question_var,
            width=1,
            font=("Microsoft YaHei UI", 9),
            relief="flat",
            bg="#fffdf7",
            fg="#18201e",
            insertbackground="#18201e",
        )
        self.question.pack(fill="x", ipady=4, pady=(0, 6))
        self.question.insert(0, "")
        self._question_placeholder = "想问什么（可不填）"
        self.question.insert(0, self._question_placeholder)
        self.question.bind("<FocusIn>", self._clear_placeholder)
        self.question.bind("<FocusOut>", self._restore_placeholder)

    def _build_buttons(self, body) -> None:
        tk = self.tk
        buttons = tk.Frame(body, bg="#f6f2e9")
        buttons.pack(fill="x", pady=(0, 6))
        self.help_btn = tk.Button(
            buttons,
            text="这里没懂",
            command=self._on_help,
            relief="flat",
            bg="#c74b2d",
            fg="#fffdf7",
            activebackground="#a83b22",
            activeforeground="#fffdf7",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
            state="disabled",
        )
        self.help_btn.pack(side="left")
        self.open_btn = tk.Button(
            buttons,
            text="打开笔记",
            command=self._on_open,
            relief="flat",
            bg="#e8e1d3",
            fg="#18201e",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=4,
            cursor="hand2",
            state="disabled",
        )
        self.open_btn.pack(side="left", padx=(6, 0))
        self.practice_btn = tk.Button(
            buttons,
            text="练一题",
            command=self._on_practice,
            relief="flat",
            bg="#e8e1d3",
            fg="#18201e",
            activebackground="#d8d0bf",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=4,
            cursor="hand2",
            state="disabled",
        )
        self.practice_btn.pack(side="left", padx=(6, 0))
        self.build_btn = tk.Button(
            buttons,
            text="为这个视频建笔记",
            command=self._on_build,
            relief="flat",
            bg="#116b63",
            fg="#fffdf7",
            activebackground="#0c514b",
            activeforeground="#fffdf7",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=4,
            cursor="hand2",
        )
        self.build_btn.pack_forget()

    def _build_answer(self, body) -> None:
        self.answer = self.tk.Text(
            body,
            width=1,
            height=5,
            wrap="word",
            relief="flat",
            bg="#fffdf7",
            fg="#18201e",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=6,
            state="disabled",
        )
        self.answer.pack(fill="both", expand=True)

    def _build_status(self, body) -> None:
        self.status_var = self.tk.StringVar(value="按 Ctrl+Alt+C 呼出 / 收起")
        self.tk.Label(
            body,
            textvariable=self.status_var,
            bg="#f6f2e9",
            fg="#6d7771",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=340,
        ).pack(fill="x", pady=(5, 0))

    def _place_window(self) -> None:
        self.root.update_idletasks()
        width, height = 388, 372
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = max(8, screen_w - width - 24)
        # Keep the status line above the Windows taskbar. Tk reports logical
        # pixels while the taskbar lives in physical pixels on scaled displays;
        # a 110px bottom reserve works for 100–150% scaling.
        y = max(8, screen_h - height - 110)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    # -- dragging -------------------------------------------------------

    def _drag_start(self, event) -> None:
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _drag_move(self, event) -> None:
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self.root.geometry(f"+{x}+{y}")

    # -- placeholder ----------------------------------------------------

    def _clear_placeholder(self, _event=None) -> None:
        if self.question.get() == self._question_placeholder:
            self.question.delete(0, "end")
            self.question.configure(fg="#18201e")

    def _restore_placeholder(self, _event=None) -> None:
        if not self.question.get().strip():
            self.question.insert(0, self._question_placeholder)
            self.question.configure(fg="#8a938d")

    def question_text(self) -> str:
        text = self.question.get().strip()
        return "" if text == self._question_placeholder else text

    # -- refresh / state -------------------------------------------------

    def _poll_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                item = self.queue.get_nowait()
                if item == "toggle":
                    self.toggle()
                elif isinstance(item, tuple) and item and item[0] == "answer":
                    self._on_answer(item[1])
        except queue.Empty:
            pass
        if not self._closed:
            self._queue_job = self.root.after(120, self._poll_queue)

    def _is_own(self, snap: dict[str, Any]) -> bool:
        """True when the foreground window is this app rather than the video.

        Clicking the floating window or the practice window makes *us* the
        foreground; the last external snapshot must be kept, otherwise the
        note would un-match every time the learner asks a question.
        """
        hwnd = int(snap.get("hwnd") or 0)
        if hwnd:
            try:
                if hwnd == int(self.root.winfo_id() or 0):
                    return True
                for child in self.root.winfo_children():
                    if isinstance(child, self.tk.Toplevel) and int(child.winfo_id() or 0) == hwnd:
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
            if not self._is_own(snap):
                self.snapshot = snap
                match = match_run(self.settings, snap)
                if match and (not self.run or match["run_id"] != self.run["run_id"]):
                    self._select_run(match)
                elif not match:
                    self._clear_run()
            self._refresh_pending()
            self._refresh_playhead()
            self._write_state()
        except Exception as exc:
            self.status_var.set(f"识别出错：{type(exc).__name__}: {exc}")
        if not self._closed:
            self._refresh_job = self.root.after(1500, self._refresh)

    def _select_run(self, run: dict[str, Any]) -> None:
        if self.run and self.run.get("run_id") != run.get("run_id"):
            self._close_practice()
        self.run = run
        ui = read_ui_t(self.settings, run["run_id"])
        self.t = float(ui.get("t") or 0.0)
        self._time_dirty = False
        self.time_var.set(format_timestamp(self.t))
        title = truncate_text(str(run.get("title") or run["run_id"]), 34)
        self.target_var.set(f"已接入：{title}")
        source = str(ui.get("source") or "section")
        if source == "player" and ui.get("fresh"):
            self.meta_var.set(f"{run['run_id']} · 实时播放中 · {run.get('match_reason', '')}")
            self.status_var.set("正在跟随浏览器播放头；点「这里没懂」就取当前这一秒。")
        else:
            self.meta_var.set(f"{run['run_id']} · 上次定位 {format_timestamp(self.t)} · {run.get('match_reason', '')}")
            self.status_var.set("停在你上次定位的那一段；不对就在上面改秒数。")
        self.dot.configure(fg="#116b63")
        self.help_btn.configure(state="normal")
        self.open_btn.configure(state="normal")
        self.exercises = load_run_exercises(run["work_dir"])
        self.practice_btn.configure(state="normal" if self.exercises else "disabled")
        self._hide_build()

    def _mark_time_edit(self, _event=None) -> None:
        self._time_dirty = True

    def _refresh_playhead(self) -> None:
        """Follow the browser player without stealing the user's edit box.

        Streamlit cannot push currentTime to Tk. The player POSTs it to the
        local API, which writes ui_state.json; this poll is the receiving end.
        While the learner is typing a timestamp we do not overwrite the entry.
        """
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
            if str(ui.get("source") or "") == "player" and ui.get("fresh"):
                self.meta_var.set(
                    f"{self.run['run_id']} · 实时 {format_timestamp(value)} · {self.run.get('match_reason', '')}"
                )
        except Exception:
            pass

    def _show_build(self) -> None:
        if not self.build_btn.winfo_manager():
            self.build_btn.pack(side="left", padx=(6, 0))

    def _hide_build(self) -> None:
        if self.build_btn.winfo_manager():
            self.build_btn.pack_forget()

    def _clear_run(self) -> None:
        if self.run is None:
            if not self.pending_job:
                url = str(self.snapshot.get("url") or "")
                self.target_var.set("没找到对应的笔记")
                self.meta_var.set(truncate_text(str(self.snapshot.get("title") or "当前窗口没有标题"), 44))
                self.dot.configure(fg="#9a5b16")
                self.help_btn.configure(state="disabled")
                self.open_btn.configure(state="disabled")
                self.practice_btn.configure(state="disabled")
                self.exercises = []
                if is_video_url(url):
                    self._show_build()
                else:
                    self._hide_build()
            return
        self.run = None
        self._close_practice()
        self.exercises = []
        self.target_var.set("没找到对应的笔记")
        self.meta_var.set("先在 ClassMate 里跑一次这个视频，或点右边直接建笔记。")
        self.dot.configure(fg="#9a5b16")
        self.help_btn.configure(state="disabled")
        self.open_btn.configure(state="disabled")
        self.practice_btn.configure(state="disabled")
        url = str(self.snapshot.get("url") or "")
        if is_video_url(url):
            self._show_build()
        else:
            self._hide_build()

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
                    self._select_run(run)
                    self.status_var.set("笔记建好了，已经接上。")
                    return
        try:
            from . import runner

            status = runner.job_status(self.settings, run_id)
            if status.get("status") == "failed":
                self.pending_job = None
                self.status_var.set(f"建笔记失败：{truncate_text(str(status.get('state', {}).get('error') or '看日志'), 80)}")
        except Exception:
            pass

    def _write_state(self) -> None:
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
            "t": self.t,
            "playhead": read_ui_t(self.settings, self.run["run_id"]) if self.run else {},
            "status": self.status_var.get(),
            "last_answer": truncate_text(self._last_answer, 600),
            "hotkey_error": getattr(self.hotkey, "error", ""),
        }
        write_desktop_state(self.settings, payload)

    # -- actions --------------------------------------------------------

    def _apply_time(self) -> None:
        raw = self.time_var.get().strip()
        if not re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d+)?", raw or ""):
            self.status_var.set("时间格式不对，用 02:10 或 130。")
            return
        value = parse_timestamp(raw)
        self.t = max(0.0, float(value))
        self._time_dirty = False
        if self.run and float(self.run.get("duration") or 0) > 0:
            self.t = min(self.t, float(self.run["duration"]))
        self.time_var.set(format_timestamp(self.t))
        if self.run:
            write_ui_t(self.settings, self.run["run_id"], self.t, source="ui")
            self.meta_var.set(f"{self.run['run_id']} · 当前 {format_timestamp(self.t)}")
        self.status_var.set(f"已定位到 {format_timestamp(self.t)}。")

    def _on_help(self) -> None:
        if not self.run:
            self.status_var.set("先让课伴跑一次这个视频，或点“为这个视频建笔记”。")
            return
        self._apply_time()
        run = dict(self.run)
        t = float(self.t)
        question = self.question_text()
        self.help_btn.configure(state="disabled", text="读这一段…")
        self.status_var.set(f"只读 {format_timestamp(t)} 附近这一段，不读整节课。")
        threading.Thread(target=self._explain_worker, args=(run, t, question), daemon=True).start()

    def _explain_worker(self, run: dict[str, Any], t: float, question: str) -> None:
        try:
            from . import segment_help

            result = segment_help.explain_segment(
                work_dir=run["work_dir"],
                t=t,
                settings=self.settings,
                question=question,
                video_title=str(run.get("title") or ""),
            )
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self.queue.put(("answer", result))

    def _on_answer(self, result: dict[str, Any]) -> None:
        self.help_btn.configure(state="normal", text="这里没懂")
        if not result.get("ok"):
            self.status_var.set(f"没解释成：{truncate_text(str(result.get('error') or '未知错误'), 90)}")
            self._set_answer(str(result.get("error") or "没解释成。"))
            return
        segment = result.get("segment") or {}
        self._last_answer = str(result.get("answer") or "")
        self._set_answer(self._last_answer)
        self.status_var.set(f"已写回笔记 · {segment.get('start', '')}–{segment.get('end', '')}")
        if self.run:
            write_ui_t(self.settings, self.run["run_id"], self.t)
        self._write_state()

    def _set_answer(self, text: str) -> None:
        self.answer.configure(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.insert("1.0", text)
        self.answer.configure(state="disabled")

    def _on_open(self) -> None:
        if self.run:
            webbrowser.open(f"http://127.0.0.1:8501/?run={self.run['run_id']}&t={int(self.t)}")
        elif self.snapshot.get("url"):
            webbrowser.open(str(self.snapshot["url"]))
        else:
            self.status_var.set("没有可打开的笔记或链接。")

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
        self.target_var.set("正在为当前视频建笔记…")
        self.meta_var.set(f"{job['run_id']} · 后台处理中")
        self.dot.configure(fg="#9a5b16")
        self.status_var.set("建好后会自动接上；先不用等。")

    # -- practice -------------------------------------------------------

    def _on_practice(self) -> None:
        if not self.run:
            self.status_var.set("先让课伴跑一次这个视频，再练这一节。")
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

    def _close_practice(self) -> None:
        if self.practice_window is not None:
            try:
                self.practice_window.close()
            except Exception:
                pass
            self.practice_window = None

    def toggle(self) -> None:
        if self.root.state() == "withdrawn":
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.status_var.set("已呼出。")
            self._refresh_once()
        else:
            self.hide()

    def _refresh_once(self) -> None:
        try:
            snap = capture_foreground()
            if self._is_own(snap):
                return
            self.snapshot = snap
            match = match_run(self.settings, self.snapshot)
            if match:
                self._select_run(match)
            else:
                self._clear_run()
        except Exception:
            pass

    def hide(self) -> None:
        self.root.withdraw()

    def destroy(self) -> None:
        """Stop the polling timers and tear the window down.

        When a caller supplied the Tk root, only the widgets this assistant
        packed into it are removed; the root itself stays alive.
        """
        self._closed = True
        for job in (self._refresh_job, self._queue_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self._refresh_job = None
        self._queue_job = None
        self._close_practice()
        try:
            if self._owns_root:
                self.root.destroy()
            else:
                for widget in (getattr(self, "header", None), getattr(self, "body", None)):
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
