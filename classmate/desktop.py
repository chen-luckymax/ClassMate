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

from . import desktop_theme
from .config import Settings
from .desktop_practice import PracticeWindow, describe_result, load_run_exercises
from .run_index import pick_best_runs
from .utils import atomic_write_json, format_timestamp, parse_timestamp, read_json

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
    return pick_best_runs(runs)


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
# Desktop control file (web UI -> helper)
# ---------------------------------------------------------------------------


def desktop_command_path(settings: Settings) -> Path:
    return settings.data_dir / "desktop_command.json"


def write_desktop_command(settings: Settings, action: str = "show") -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(desktop_command_path(settings), {"action": str(action), "ts": time.time()})


# ---------------------------------------------------------------------------
# Floating ball + panel
# ---------------------------------------------------------------------------


class FloatingAssistant:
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

    # -- panel layout ---------------------------------------------------

    def _build(self) -> None:
        """Assemble the panel from regions; pack order is visual order."""
        tk = self.tk
        self.run = getattr(self, "run", None)
        self.snapshot = getattr(self, "snapshot", {})
        self.conversations = getattr(self, "conversations", {})
        self._answer_links = getattr(self, "_answer_links", [])
        self._build_header(tk)
        body = tk.Frame(
            self.root,
            bg=desktop_theme.PAPER,
            padx=desktop_theme.px(15),
            pady=desktop_theme.px(13),
        )
        body.pack(fill="both", expand=True)
        self.body = body
        self._build_context(body)
        self._build_help_button(body)
        self._build_answer(body)
        self._build_quick(body)
        self._build_question(body)
        self._build_actions(body)
        self._build_status(body)
        self._render_conversation()

    def _bind_shortcuts(self) -> None:
        try:
            self.root.bind("<Escape>", lambda _event: self.hide())
        except Exception:
            pass

    def _build_header(self, tk) -> None:
        self.header = tk.Frame(
            self.root,
            bg=desktop_theme.CARD,
            height=desktop_theme.px(62),
            highlightthickness=1,
            highlightbackground=desktop_theme.LINE,
        )
        self.header.pack(fill="x")
        self.header.pack_propagate(False)

        self._icon_photo = desktop_theme.load_icon_photo(self.header, desktop_theme.px(38))
        if self._icon_photo is not None:
            self.icon_label = tk.Label(self.header, image=self._icon_photo, bg=desktop_theme.CARD)
            self.icon_label.pack(side="left", padx=(desktop_theme.px(16), desktop_theme.px(10)), pady=desktop_theme.px(8))
        else:
            self.icon_label = tk.Label(
                self.header,
                text="♛",
                bg=desktop_theme.CARD,
                fg=desktop_theme.ACCENT,
                font=desktop_theme.font(20, "bold"),
            )
            self.icon_label.pack(side="left", padx=(desktop_theme.px(16), desktop_theme.px(10)), pady=desktop_theme.px(6))

        title_box = tk.Frame(self.header, bg=desktop_theme.CARD)
        title_box.pack(side="left", fill="y", pady=desktop_theme.px(9))
        title_row = tk.Frame(title_box, bg=desktop_theme.CARD)
        title_row.pack(anchor="w")
        self.title = tk.Label(
            title_row,
            text="课伴",
            bg=desktop_theme.CARD,
            fg=desktop_theme.INK,
            font=desktop_theme.font(13, "bold", serif=True),
        )
        self.title.pack(side="left")
        self.dot = tk.Label(
            title_row,
            text="●",
            bg=desktop_theme.CARD,
            fg=desktop_theme.WARN,
            font=desktop_theme.font(8),
        )
        self.dot.pack(side="left", padx=(desktop_theme.px(7), 0))
        self.subtitle = tk.Label(
            title_box,
            text="陪你一起上课 · 不懂就问",
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
        )
        self.subtitle.pack(anchor="w")

        self.close = tk.Label(
            self.header,
            text="—",
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(12),
            padx=desktop_theme.px(16),
            cursor="hand2",
        )
        self.close.pack(side="right", fill="y")
        self.close.bind("<Button-1>", lambda _event: self.hide())
        for widget in (self.header, self.icon_label, title_box, title_row, self.title, self.subtitle):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

    def _build_context(self, body) -> None:
        tk = self.tk
        self.context_card = desktop_theme.card(body, padx=13, pady=11)
        self.context_card.pack(fill="x", pady=(0, desktop_theme.px(9)))

        top = tk.Frame(self.context_card, bg=desktop_theme.CARD)
        top.pack(fill="x")
        self.target_var = tk.StringVar(value="正在识别当前窗口…")
        self.meta_var = tk.StringVar(value="")
        self.time_var = tk.StringVar(value="00:00")

        tk.Label(
            top,
            text="正在陪你上",
            bg=desktop_theme.CARD,
            fg=desktop_theme.ACCENT,
            font=desktop_theme.font(8, "bold"),
        ).pack(side="left")
        self.open_btn = desktop_theme.button(
            top,
            "打开网页",
            self._on_open,
            kind="ghost",
            size=8,
            padx=6,
            pady=1,
            state="disabled",
        )
        self.open_btn.pack(side="right")

        self.target = tk.Label(
            self.context_card,
            textvariable=self.target_var,
            bg=desktop_theme.CARD,
            fg=desktop_theme.INK,
            font=desktop_theme.font(10, "bold"),
            anchor="w",
            justify="left",
            wraplength=desktop_theme.px(440),
        )
        self.target.pack(fill="x", pady=(desktop_theme.px(4), desktop_theme.px(1)))
        self.meta = tk.Label(
            self.context_card,
            textvariable=self.meta_var,
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
            anchor="w",
            justify="left",
            wraplength=desktop_theme.px(440),
        )
        self.meta.pack(fill="x")

        time_row = tk.Frame(self.context_card, bg=desktop_theme.CARD)
        time_row.pack(fill="x", pady=(desktop_theme.px(8), 0))
        tk.Label(
            time_row,
            text="定位",
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
        ).pack(side="left")
        self.time_entry = tk.Entry(
            time_row,
            textvariable=self.time_var,
            width=8,
            font=desktop_theme.font(9, mono=True),
            relief="flat",
            bg=desktop_theme.PAPER,
            fg=desktop_theme.INK,
            insertbackground=desktop_theme.INK,
            highlightthickness=1,
            highlightbackground=desktop_theme.LINE,
            highlightcolor=desktop_theme.ACCENT,
        )
        self.time_entry.pack(side="left", padx=(desktop_theme.px(7), desktop_theme.px(6)), ipady=desktop_theme.px(3))
        self.time_entry.bind("<KeyRelease>", self._mark_time_edit)
        self.time_entry.bind("<Button-1>", self._mark_time_edit)
        self.time_entry.bind("<Return>", lambda _event: self._apply_time())
        self.jump_btn = desktop_theme.button(
            time_row,
            "跳到这一秒",
            self._apply_time,
            kind="ghost",
            size=8,
            padx=6,
            pady=1,
        )
        self.jump_btn.pack(side="left")

    def _build_help_button(self, body) -> None:
        self.help_btn = desktop_theme.button(
            body,
            "这一段没懂 · 用大白话讲",
            self._on_help,
            kind="primary",
            size=10,
            bold=True,
            pady=8,
            state="disabled",
        )
        self.help_btn.pack(fill="x", pady=(0, desktop_theme.px(9)))

    def _build_answer(self, body) -> None:
        tk = self.tk
        wrapper = tk.Frame(
            body,
            bg=desktop_theme.CARD,
            highlightthickness=1,
            highlightbackground=desktop_theme.LINE,
            highlightcolor=desktop_theme.LINE,
        )
        wrapper.pack(fill="both", expand=True, pady=(0, desktop_theme.px(9)))
        self._answer_scroll = tk.Scrollbar(wrapper, orient="vertical")
        self._answer_scroll.pack(side="right", fill="y")
        self.answer = tk.Text(
            wrapper,
            width=1,
            height=10,
            wrap="word",
            relief="flat",
            bd=0,
            bg=desktop_theme.CARD,
            fg=desktop_theme.INK,
            font=desktop_theme.font(9),
            padx=desktop_theme.px(12),
            pady=desktop_theme.px(10),
            spacing1=desktop_theme.px(2),
            spacing3=desktop_theme.px(3),
            state="disabled",
            cursor="arrow",
            yscrollcommand=self._answer_scroll.set,
        )
        self._answer_scroll.configure(command=self.answer.yview)
        self.answer.pack(side="left", fill="both", expand=True)
        self.answer.tag_configure("sys", foreground=desktop_theme.MUTED, font=desktop_theme.font(9), spacing1=desktop_theme.px(4), spacing3=desktop_theme.px(7))
        self.answer.tag_configure("user_label", foreground=desktop_theme.ACCENT, font=desktop_theme.font(8, "bold"), spacing1=desktop_theme.px(9))
        self.answer.tag_configure("assistant_label", foreground=desktop_theme.TEAL, font=desktop_theme.font(8, "bold"), spacing1=desktop_theme.px(11))
        self.answer.tag_configure("body", foreground=desktop_theme.INK, font=desktop_theme.font(10), spacing1=desktop_theme.px(2), spacing3=desktop_theme.px(5))
        self.answer.tag_configure("error", foreground=desktop_theme.BAD, font=desktop_theme.font(9), spacing1=desktop_theme.px(2), spacing3=desktop_theme.px(4))
        self.answer.tag_configure("ts", foreground=desktop_theme.ACCENT, font=desktop_theme.font(9, "bold"), underline=True)

    def _build_quick(self, body) -> None:
        tk = self.tk
        quick = tk.Frame(body, bg=desktop_theme.PAPER)
        quick.pack(fill="x", pady=(0, desktop_theme.px(7)))
        self.quick_btns: list[Any] = []
        presets = (
            ("说人话", "这里讲得太绕了，请用大白话再讲一遍，并配一个生活化的例子。"),
            ("举个例子", "请给一个最小、能照着敲的例子，帮我理解当前这一段。"),
            ("为什么？", "当前这一段为什么要这样做？不这样做会怎样？"),
            ("有什么坑？", "当前这一段里新手最容易踩什么坑？怎么避开？"),
        )
        for index, (label, preset) in enumerate(presets):
            quick.columnconfigure(index, weight=1, uniform="quick")
            btn = desktop_theme.button(
                quick,
                label,
                lambda value=preset: self._ask(value),
                kind="soft",
                size=8,
                padx=4,
                pady=3,
                state="disabled",
            )
            btn.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else desktop_theme.px(4), 0))
            self.quick_btns.append(btn)

    def _build_question(self, body) -> None:
        tk = self.tk
        row = tk.Frame(body, bg=desktop_theme.PAPER)
        row.pack(fill="x", pady=(0, desktop_theme.px(7)))
        self.question_var = tk.StringVar()
        self.question = tk.Entry(
            row,
            textvariable=self.question_var,
            width=1,
            font=desktop_theme.font(9),
            relief="flat",
            bg=desktop_theme.CARD,
            fg=desktop_theme.INK,
            insertbackground=desktop_theme.INK,
            highlightthickness=1,
            highlightbackground=desktop_theme.LINE,
            highlightcolor=desktop_theme.ACCENT,
        )
        self.question.pack(side="left", fill="x", expand=True, ipady=desktop_theme.px(6))
        self._question_placeholder = "这一段哪里没懂？直接问…"
        self.question.insert(0, self._question_placeholder)
        self.question.configure(fg="#8a938d")
        self._question_has_placeholder = True
        self.question.bind("<FocusIn>", self._clear_placeholder)
        self.question.bind("<FocusOut>", self._restore_placeholder)
        self.question.bind("<Return>", lambda _event: self._on_send())

        self.send_btn = desktop_theme.button(
            row,
            "发送",
            self._on_send,
            kind="primary",
            size=9,
            bold=True,
            padx=9,
            pady=5,
        )
        self.send_btn.pack(side="left", padx=(desktop_theme.px(7), 0))
        self.voice_btn = desktop_theme.button(
            row,
            "语音",
            self._on_voice,
            kind="secondary",
            size=9,
            padx=8,
            pady=5,
        )
        self.voice_btn.pack(side="left", padx=(desktop_theme.px(7), 0))

    def _build_actions(self, body) -> None:
        actions = self.tk.Frame(body, bg=desktop_theme.PAPER)
        actions.pack(fill="x")
        self.practice_btn = desktop_theme.button(
            actions,
            "练一题",
            self._on_practice,
            kind="secondary",
            size=9,
            padx=9,
            pady=4,
            state="disabled",
        )
        self.practice_btn.pack(side="left")
        self.build_btn = desktop_theme.button(
            actions,
            "为这个视频建笔记",
            self._on_build,
            kind="teal",
            size=9,
            bold=True,
            padx=9,
            pady=4,
        )
        self.build_btn.pack_forget()

    def _build_status(self, body) -> None:
        self.status_var = self.tk.StringVar(value="按 Ctrl+Alt+C 呼出 / 收起")
        self.status_label = self.tk.Label(
            body,
            textvariable=self.status_var,
            bg=desktop_theme.PAPER,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
            anchor="w",
            justify="left",
            wraplength=desktop_theme.px(455),
        )
        self.status_label.pack(fill="x", pady=(desktop_theme.px(7), 0))

    # -- floating ball --------------------------------------------------

    def _build_orb(self) -> None:
        tk = self.tk
        orb = tk.Toplevel(self.root)
        orb.overrideredirect(True)
        orb.attributes("-topmost", True)
        orb.configure(bg=self.TRANSPARENT_KEY)
        try:
            orb.attributes("-transparentcolor", self.TRANSPARENT_KEY)
        except Exception:
            pass
        orb.title("课伴")
        desktop_theme.apply_window_icon(orb)
        self.orb = orb

        size = desktop_theme.px(self.ORB_SIZE)
        canvas = tk.Canvas(
            orb,
            width=size,
            height=size,
            bg=self.TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        canvas.pack(fill="both", expand=True)
        self.orb_canvas = canvas
        photo = desktop_theme.load_icon_photo(orb, size)
        if photo is not None:
            canvas.create_image(size // 2, size // 2, image=photo)
        else:
            canvas.create_oval(5, 5, size - 5, size - 5, fill=desktop_theme.INK, outline=desktop_theme.ACCENT, width=2)
            canvas.create_polygon(
                size * 0.28, size * 0.36, size * 0.42, size * 0.56, size * 0.5, size * 0.28,
                size * 0.58, size * 0.56, size * 0.72, size * 0.36, size * 0.66, size * 0.68,
                size * 0.34, size * 0.68, fill="#ffffff", outline="",
            )
        # 悬浮球就是网站标签页里的那枚皇冠徽章，不加多余的小圆点，保持干净一致。
        self._orb_status_item = None

        screen_w = orb.winfo_screenwidth()
        screen_h = orb.winfo_screenheight()
        x = max(8, screen_w - size - 26)
        y = max(8, int(screen_h * 0.55))
        saved = read_desktop_state(self.settings).get("orb_pos") or {}
        if isinstance(saved, dict):
            try:
                sx, sy = int(saved.get("x")), int(saved.get("y"))
                if 0 <= sx <= screen_w - size and 0 <= sy <= screen_h - size:
                    x, y = sx, sy
            except (TypeError, ValueError):
                pass
        orb.geometry(f"{size}x{size}+{x}+{y}")
        self._orb_visible = True

        # Tk fires a binding on the Toplevel *and* the child Canvas for one
        # click. Binding both made the first handler open the panel and the
        # second immediately close it again. Bind the canvas only.
        canvas.bind("<ButtonPress-1>", self._orb_press)
        canvas.bind("<B1-Motion>", self._orb_motion)
        canvas.bind("<ButtonRelease-1>", self._orb_release)
        canvas.bind("<Button-3>", self._orb_menu)
        canvas.bind("<Enter>", self._show_orb_tip)
        canvas.bind("<Leave>", self._hide_orb_tip)

    def _orb_press(self, event) -> None:
        self._orb_dragged = False
        self._orb_origin = (event.x_root, event.y_root, self.orb.winfo_x(), self.orb.winfo_y())
        self._hide_orb_tip()

    def _orb_motion(self, event) -> None:
        if not self.orb:
            return
        start_x, start_y, win_x, win_y = self._orb_origin
        dx, dy = event.x_root - start_x, event.y_root - start_y
        if abs(dx) + abs(dy) > 5:
            self._orb_dragged = True
        if self._orb_dragged:
            self.orb.geometry(f"+{win_x + dx}+{win_y + dy}")

    def _orb_release(self, _event) -> None:
        if self._orb_dragged:
            # Persist the position alongside the helper state.
            state = read_desktop_state(self.settings)
            state["orb_pos"] = {"x": self.orb.winfo_x(), "y": self.orb.winfo_y()}
            write_desktop_state(self.settings, state)
            if self._panel_is_visible():
                self._place_window()
            return
        if self._panel_is_visible():
            self.hide()
        else:
            self.show_panel()

    def _orb_menu(self, event) -> None:
        if not self.orb:
            return
        menu = self.tk.Menu(self.orb, tearoff=0)
        menu.add_command(label="打开课伴", command=self.show_panel)
        menu.add_command(label="打开课伴网页", command=self._open_site)
        menu.add_separator()
        menu.add_command(label="退出课伴", command=self.quit_app)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _open_site(self) -> None:
        if self.run:
            webbrowser.open(f"http://127.0.0.1:8501/?run={self.run['run_id']}&t={int(self.t)}")
        else:
            webbrowser.open("http://127.0.0.1:8501/")

    def _show_orb_tip(self, _event=None) -> None:
        if not self.orb or self._orb_tip is not None or self._panel_is_visible():
            return
        try:
            tip = self.tk.Toplevel(self.orb)
            tip.overrideredirect(True)
            tip.attributes("-topmost", True)
            tip.title("课伴提示")
            tip.configure(bg=desktop_theme.INK)
            label = self.tk.Label(
                tip,
                text="课伴 · 点我问问",
                bg=desktop_theme.INK,
                fg=desktop_theme.CARD,
                font=desktop_theme.font(8),
                padx=desktop_theme.px(9),
                pady=desktop_theme.px(5),
            )
            label.pack()
            self.orb.update_idletasks()
            x = self.orb.winfo_x() - desktop_theme.px(108)
            y = self.orb.winfo_y() + desktop_theme.px(22)
            if x < desktop_theme.px(4):
                x = self.orb.winfo_x() + desktop_theme.px(self.ORB_SIZE) + desktop_theme.px(4)
            tip.geometry(f"+{max(4, x)}+{max(4, y)}")
            self._orb_tip = tip
        except Exception:
            self._orb_tip = None

    def _hide_orb_tip(self, _event=None) -> None:
        if self._orb_tip is not None:
            try:
                self._orb_tip.destroy()
            except Exception:
                pass
            self._orb_tip = None

    def _set_orb_status(self, color: str) -> None:
        if self.orb_canvas is None or self._orb_status_item is None:
            return
        try:
            self.orb_canvas.itemconfigure(self._orb_status_item, fill=color)
        except Exception:
            pass

    # -- window placement / dragging ------------------------------------

    def _place_window(self) -> None:
        try:
            self.root.update_idletasks()
            width, height = self.panel_width, self.panel_height
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            if self.orb is not None and self.orb.winfo_exists():
                ox, oy = self.orb.winfo_x(), self.orb.winfo_y()
                x = ox - width - desktop_theme.px(14)
                y = oy - desktop_theme.px(180)
            else:
                x = screen_w - width - desktop_theme.px(24)
                y = screen_h - height - desktop_theme.px(110)
            margin_x = desktop_theme.px(8)
            margin_y = desktop_theme.px(8)
            x = max(margin_x, min(x, max(margin_x, screen_w - width - margin_x)))
            y = max(margin_y, min(y, max(margin_y, screen_h - height - desktop_theme.px(56))))
            self.root.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    def _drag_start(self, event) -> None:
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _drag_move(self, event) -> None:
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self.root.geometry(f"+{x}+{y}")

    # -- placeholder ----------------------------------------------------

    def _clear_placeholder(self, _event=None) -> None:
        if getattr(self, "_question_has_placeholder", False) or self.question.get() == self._question_placeholder:
            self.question.delete(0, "end")
            self.question.configure(fg=desktop_theme.INK)
            self._question_has_placeholder = False

    def _restore_placeholder(self, _event=None) -> None:
        if not self.question.get().strip():
            self.question.insert(0, self._question_placeholder)
            self.question.configure(fg="#8a938d")
            self._question_has_placeholder = True

    def _clear_question(self) -> None:
        self.question.delete(0, "end")
        self.question.configure(fg="#8a938d")
        self._question_has_placeholder = True
        self.question.insert(0, self._question_placeholder)

    def question_text(self) -> str:
        text = self.question.get().strip()
        if getattr(self, "_question_has_placeholder", False) or text == self._question_placeholder:
            return ""
        return text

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
        title = desktop_theme.brief(str(run.get("title") or run["run_id"]), 34)
        self.target_var.set(f"已接入：{title}")
        source = str(ui.get("source") or "section")
        live = source == "player" and bool(ui.get("fresh"))
        if live:
            self.meta_var.set(f"当前 {format_timestamp(self.t)} · 正在跟播 · {run.get('match_reason', '')}")
            self.status_var.set("已接上，正在跟着播放器走。直接问，或者点「这一段没懂」。")
        else:
            self.meta_var.set(f"当前 {format_timestamp(self.t)} · 上次定位 · {run.get('match_reason', '')}")
            self.status_var.set("已接上笔记；没跟上播放器的话，可以在上面改时间。")
        self.dot.configure(fg=desktop_theme.TEAL)
        self._set_orb_status(desktop_theme.TEAL if live else desktop_theme.ACCENT)
        self.help_btn.configure(state="normal")
        self.open_btn.configure(state="normal")
        for btn in getattr(self, "quick_btns", []):
            btn.configure(state="normal")
        self.exercises = load_run_exercises(run["work_dir"])
        self.practice_btn.configure(state="normal" if self.exercises else "disabled")
        self._hide_build()
        self._render_conversation()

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
            if str(ui.get("source") or "") == "player" and ui.get("fresh"):
                self.meta_var.set(
                    f"当前 {format_timestamp(value)} · 正在跟播 · {self.run.get('match_reason', '')}"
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
        if self.run is None:
            if not self.pending_job:
                url = str(self.snapshot.get("url") or "")
                self.target_var.set("没找到对应的笔记")
                self.meta_var.set(desktop_theme.brief(str(self.snapshot.get("title") or "当前窗口没有标题"), 44))
                self.dot.configure(fg=desktop_theme.WARN)
                self._set_orb_status(desktop_theme.WARN)
                self.help_btn.configure(state="disabled")
                self.open_btn.configure(state="disabled")
                self.practice_btn.configure(state="disabled")
                for btn in getattr(self, "quick_btns", []):
                    btn.configure(state="disabled")
                self.exercises = []
                if is_video_url(url):
                    self._show_build()
                    self.status_var.set("这个视频还没建笔记；点下面「为这个视频建笔记」。")
                else:
                    self._hide_build()
                    self.status_var.set("打开一个课程视频，我会自动接上笔记。")
                self._render_conversation()
            return
        self.run = None
        self._close_practice()
        self.exercises = []
        self.target_var.set("没找到对应的笔记")
        self.meta_var.set("先在课伴网页里跑一次这个视频，或点下面直接建笔记。")
        self.dot.configure(fg=desktop_theme.WARN)
        self._set_orb_status(desktop_theme.WARN)
        self.help_btn.configure(state="disabled")
        self.open_btn.configure(state="disabled")
        self.practice_btn.configure(state="disabled")
        for btn in getattr(self, "quick_btns", []):
            btn.configure(state="disabled")
        url = str(self.snapshot.get("url") or "")
        if is_video_url(url):
            self._show_build()
        else:
            self._hide_build()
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
                    self._select_run(run)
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
        self.t = max(0.0, float(value))
        self._time_dirty = False
        if self.run and float(self.run.get("duration") or 0) > 0:
            self.t = min(self.t, float(self.run["duration"]))
        self.time_var.set(format_timestamp(self.t))
        if self.run:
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

    def _ask(self, question: str, *, at_t: float | None = None) -> None:
        if not self.run:
            self.status_var.set("先打开一节课的视频，我会自动接上笔记。")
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
        self._answer_busy = True
        self.help_btn.configure(state="disabled", text="课伴正在看这一段…")
        self.send_btn.configure(state="disabled")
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
        self._answer_busy = False
        self.help_btn.configure(state="normal", text="这一段没懂 · 用大白话讲")
        self.send_btn.configure(state="normal")
        run_id = str(result.get("run_id") or "")
        current = bool(self.run and self.run.get("run_id") == run_id)
        if result.get("ok"):
            answer = str(result.get("answer") or "").strip()
            self._chat(run_id).append({"role": "assistant", "content": answer})
            self._last_answer = answer
            if current:
                segment = result.get("segment") or {}
                self._render_conversation()
                if segment.get("start"):
                    self.status_var.set(f"答好了 · 看了字幕 {segment.get('start')}–{segment.get('end')}")
                else:
                    self.status_var.set("答好了。")
            self._write_state()
            return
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
            self.status_var.set("先打开一节课的视频，再按语音问我。")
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
                self.status_var.set(f"没录上音：{error}")
                return
            if getattr(audio, "size", 0) == 0:
                self._reset_voice_button()
                self.status_var.set("没录到声音，再试一次。")
                return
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
            self.status_var.set("正在听你说… 说完再点一次「停止并发送」。")
            self.root.after(700, self._check_voice_ready)
        except Exception as exc:
            self.recorder = None
            self._reset_voice_button()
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
            self.status_var.set("没听清，再说一次试试。")
            return
        if not self.run or str(payload.get("run_id") or "") != self.run.get("run_id"):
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
        elif self.snapshot.get("url"):
            webbrowser.open(str(self.snapshot["url"]))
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
        self.target_var.set("正在为当前视频建笔记…")
        self.meta_var.set(f"{job['run_id']} · 后台处理中")
        self.dot.configure(fg=desktop_theme.WARN)
        self._set_orb_status(desktop_theme.WARN)
        self.status_var.set("建好后会自动接上；可以先继续看视频。")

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
        self.status_var.set("已呼出。直接问，或者点「这一段没懂」。")
        try:
            self._write_state()
        except Exception:
            pass

    def hide(self) -> None:
        self._panel_shown = False
        self.root.withdraw()
        try:
            self._write_state()
        except Exception:
            pass

    def toggle(self) -> None:
        if self._panel_is_visible():
            self.hide()
        else:
            self.show_panel()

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