"""Course matching, playhead state and Windows foreground detection.

Pure-ish data/window helpers used by the desktop companion. Keeping them out
of ``desktop.py`` keeps the Tk window controller focused on UI and commands.
"""

from __future__ import annotations

import ctypes
import difflib
import math
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import Settings
from .run_index import pick_best_runs
from .utils import atomic_write_json, read_json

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
INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
BROWSER_SUFFIX = re.compile(
    r"(?:[\s\u00a0_\-–—|]+(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Opera|Vivaldi|Arc|YouTube|"
    r"哔哩哔哩(?:弹幕视频网)?|Bilibili)(?:[\s_\-–—|]+Bilibili)?)+\s*$",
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


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# Serialize atomic writes to a single state file. On Windows a concurrent
# ``os.replace`` over an existing state file intermittently fails with
# PermissionError 13; the lock queues writers and the retry absorbs a transient
# lock held by a reader / indexer.
_STATE_WRITE_LOCK = threading.Lock()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            atomic_write_json(path, payload)
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.15 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _as_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number) or number < 0 or number > 1e12:
        return default
    return number


def strip_browser_suffix(title: str) -> str:
    # Edge inserts zero-width characters in its window title (for example
    # "Microsoft\u200b Edge"), and B站 appends "_哔哩哔哩_bilibili". Both broke
    # exact title matching before, so clean them before every comparison.
    text = INVISIBLE_RE.sub("", title or "").replace("\u00a0", " ").strip()
    for _ in range(5):
        new = BROWSER_SUFFIX.sub("", text).strip(" \t_-–—|")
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


def recent_run(settings: Settings) -> dict[str, Any] | None:
    """Most recently modified course note, used when foreground matching fails."""
    runs = load_runs(settings)
    return dict(runs[0]) if runs else None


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
    with _STATE_WRITE_LOCK:
        _write_json_atomic(
            path,
            {
                "run_id": run_id,
                "t": round(float(t), 3),
                "updated_at": _now(),
                "source": str(source or "ui"),
                "playing": bool(playing),
            },
        )


# --------------------------------------------------------------------------- #
# Watching state: real-browser beacon for pages with no existing run.
#
# This is deliberately a single light snapshot (``watching.json``), not a
# second playhead store: it does not create a run and never writes
# ``videos/<id>/ui_state.json``. Freshness uses the same 20s window as
# :func:`read_ui_t`; the controller decides live from the fresh/source/playing
# signal, the beacon only records what the page reported.
# --------------------------------------------------------------------------- #

WATCHING_FRESH_WINDOW_SECONDS = 20.0


def watching_path(settings: Settings) -> Path:
    return settings.data_dir / "watching.json"


def _empty_watching() -> dict[str, Any]:
    return {
        "url": "",
        "title": "",
        "current_time": 0.0,
        "playing": False,
        "has_video": False,
        "received_at": "",
        "fresh": False,
    }


def read_watching(settings: Settings, now: float | None = None) -> dict[str, Any]:
    """Read the last real-browser watching snapshot; never raises on bad data.

    ``now`` is an optional epoch-seconds reference (tests inject a stale clock);
    when omitted the server clock is used. A missing / corrupt file returns the
    empty safe structure with ``fresh=False``.
    """
    raw = read_json(watching_path(settings), None)
    if not isinstance(raw, dict):
        return _empty_watching()
    received = str(raw.get("received_at") or "")
    fresh = False
    if received:
        try:
            updated_dt = datetime.fromisoformat(received)
            ref = datetime.fromtimestamp(now) if now is not None else datetime.now()
            fresh = (ref - updated_dt).total_seconds() < WATCHING_FRESH_WINDOW_SECONDS
        except ValueError:
            fresh = False
    return {
        "url": str(raw.get("url") or ""),
        "title": str(raw.get("title") or ""),
        "current_time": _as_float(raw.get("current_time"), 0.0),
        "playing": bool(raw.get("playing", False)),
        "has_video": bool(raw.get("has_video", False)),
        "received_at": received,
        "fresh": fresh,
    }


def write_watching(
    settings: Settings,
    *,
    url: str,
    title: str,
    current_time: float,
    playing: bool,
    has_video: bool,
    received_at: str | None = None,
) -> dict[str, Any]:
    """Persist one watching snapshot and return the re-read fresh view."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "url": str(url or ""),
        "title": str(title or "")[:200],
        "current_time": round(max(0.0, float(current_time or 0.0)), 3),
        "playing": bool(playing),
        "has_video": bool(has_video),
        "received_at": received_at or _now(),
    }
    with _STATE_WRITE_LOCK:
        _write_json_atomic(watching_path(settings), payload)
    return read_watching(settings)


def desktop_state_path(settings: Settings) -> Path:
    return settings.data_dir / "desktop_state.json"


def read_desktop_state(settings: Settings) -> dict[str, Any]:
    state = read_json(desktop_state_path(settings), {}) or {}
    return state if isinstance(state, dict) else {}


def write_desktop_state(settings: Settings, payload: dict[str, Any]) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(desktop_state_path(settings), payload)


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


def desktop_command_path(settings: Settings) -> Path:
    return settings.data_dir / "desktop_command.json"


def write_desktop_command(settings: Settings, action: str = "show", **payload: Any) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    command = {"action": str(action), "ts": time.time()}
    command.update({key: value for key, value in payload.items() if key not in {"action", "ts"}})
    atomic_write_json(desktop_command_path(settings), command)