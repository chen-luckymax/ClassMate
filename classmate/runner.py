"""Background job runner for the Streamlit UI.

Streamlit executes the script inside the request thread. Running a whole video
pipeline there means a long video outlives the browser connection and the progress
bar is meaningless. Jobs are therefore spawned as real subprocesses; the UI polls
run.json and the job log instead of blocking.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Settings
from .utils import atomic_write_json, read_json, safe_slug

PROGRESS_RE = re.compile(r"^\[\s*([0-9]+(?:\.[0-9]+)?)%\]\s*(.*)$")


def _jobs_dir(settings: Settings) -> Path:
    path = settings.data_dir / "jobs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _logs_dir(settings: Settings) -> Path:
    path = settings.data_dir / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def read_log_tail(path: str | Path, limit: int = 8000) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - limit))
            data = fh.read()
        return data.decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    except Exception as exc:
        return f"[无法读取日志] {type(exc).__name__}: {exc}"


def parse_progress(log_text: str) -> tuple[str, float]:
    """Pick the last progress line the CLI printed to stderr."""
    message, value = "", 0.0
    for line in log_text.splitlines():
        match = PROGRESS_RE.match(line.strip())
        if match:
            value = min(1.0, max(0.0, float(match.group(1)) / 100.0))
            message = match.group(2).strip()
    return message, value


def start_job(
    settings: Settings,
    source: str,
    *,
    subtitle: str | None = None,
    cookies: str | None = None,
    cookies_from_browser: str | None = None,
    quick: dict[str, Any] | None = None,
    run_id: str | None = None,
    scenario: str | None = None,
) -> dict[str, Any]:
    # Microseconds prevent two jobs for the same source started in the same
    # second from sharing a work directory and moving each other to .bak.
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    stem = Path(source).stem if not source.lower().startswith("http") else source
    if quick:
        default_id = f"{stamp}_quick_{safe_slug(stem, 'clip')[:24]}"
    else:
        default_id = f"{stamp}_{safe_slug(stem, 'run')[:36]}"
    run_id = safe_slug(run_id or default_id, "run")

    log_path = _logs_dir(settings) / f"{run_id}.log"
    args = [sys.executable, "-m", "classmate.cli"]
    if quick:
        args += [
            "quick",
            source,
            "--start",
            str(quick.get("start", "00:00")),
            "--minutes",
            str(int(quick.get("minutes", 3))),
        ]
    else:
        args += ["run", source]
        if subtitle:
            args += ["--subtitle", subtitle]
    if cookies_from_browser:
        args += ["--cookies-from-browser", cookies_from_browser]
    elif cookies:
        args += ["--cookies", cookies]
    args += ["--run-id", run_id]
    if scenario:
        args += ["--scenario", scenario]

    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            args,
            cwd=str(settings.root),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=creationflags,
            start_new_session=(os.name != "nt"),
        )
    job = {
        "run_id": run_id,
        "pid": proc.pid,
        "log": str(log_path),
        "source": source,
        "mode": "quick" if quick else "full",
        "quick": quick or {},
        "cookies_from_browser": cookies_from_browser or "",
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    atomic_write_json(_jobs_dir(settings) / f"{run_id}.json", job)
    return job


def get_job(settings: Settings, run_id: str) -> dict[str, Any]:
    return read_json(_jobs_dir(settings) / f"{run_id}.json", {}) or {}


def job_status(settings: Settings, run_id: str) -> dict[str, Any]:
    work_dir = settings.data_dir / "videos" / run_id
    state = read_json(work_dir / "run.json", {}) or {}
    job = get_job(settings, run_id)
    log_path = job.get("log") or str(_logs_dir(settings) / f"{run_id}.log")
    log_text = read_log_tail(log_path)
    message, progress = parse_progress(log_text)
    alive = _pid_alive(job.get("pid")) if job else False
    status = state.get("status")
    if not status:
        if alive:
            status = "running"
        elif job:
            # The process died before writing run.json. Read its last words instead of
            # reporting "starting" forever.
            status = "failed" if re.search(r"(RUN|QUICK) FAILED|Traceback|Error:", log_text) else "exited"
        else:
            status = "unknown"
        if status == "failed" and not state.get("error"):
            state = dict(state)
            state["error"] = _last_error_line(log_text) or "进程异常退出，见日志"
    return {
        "run_id": run_id,
        "status": status,
        "message": message,
        "progress": progress,
        "alive": alive,
        "log": log_path,
        "job": job,
        "state": state,
        "work_dir": str(work_dir),
    }


def _last_error_line(log_text: str) -> str:
    for line in reversed(log_text.splitlines()):
        if re.search(r"(RUN|QUICK) FAILED|LIVE NOTE FAILED|Traceback|Error:", line):
            return line.strip()[:300]
    return ""


def stop_job(settings: Settings, run_id: str) -> bool:
    job = get_job(settings, run_id)
    pid = job.get("pid")
    if not pid or not _pid_alive(pid):
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            os.kill(int(pid), 15)
        return True
    except Exception:
        return False


def recent_jobs(settings: Settings, limit: int = 8) -> list[dict[str, Any]]:
    root = _jobs_dir(settings)
    jobs = []
    for path in sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        data = read_json(path, {}) or {}
        if data and data.get("mode") != "desktop":
            jobs.append(data)
        if len(jobs) >= limit:
            break
    return jobs


def _desktop_job_path(settings: Settings) -> Path:
    return _jobs_dir(settings) / "desktop.json"


def _read_desktop_pid_file(settings: Settings) -> int | None:
    path = settings.data_dir / "run" / "desktop.pid"
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except Exception:
        return None


def _alive_desktop_pid(settings: Settings, job: dict[str, Any], state: dict[str, Any]) -> int | None:
    """start.ps1 records desktop.pid; runner records jobs/desktop.json; the
    helper itself records its pid in desktop_state.json. Honour all three so
    the settings page does not offer "启动" while a floating ball is already on
    screen."""
    for candidate in (job.get("pid"), _read_desktop_pid_file(settings), state.get("pid")):
        try:
            pid = int(candidate) if candidate else None
        except (TypeError, ValueError):
            pid = None
        if pid and _pid_alive(pid):
            return pid
    return None


def start_desktop_assistant(settings: Settings, *, hidden: bool = True, hotkey: str = "ctrl+alt+c") -> dict[str, Any]:
    """Start the global-hotkey + floating-window helper as a child process.

    It must be a separate process: Tkinter owns its main loop, and a Streamlit
    rerun would otherwise tear the hotkey thread down.
    """
    if os.name != "nt":
        raise RuntimeError("桌面助手目前只支持 Windows")
    current = desktop_assistant_status(settings)
    if current.get("alive"):
        return current.get("job", {})
    log_path = _logs_dir(settings) / "desktop.log"
    args = [sys.executable, "-m", "classmate", "desktop", "--hotkey", hotkey]
    if hidden:
        args.append("--hidden")
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            args,
            cwd=str(settings.root),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=creationflags,
            start_new_session=(os.name != "nt"),
        )
    job = {
        "run_id": "desktop",
        "pid": proc.pid,
        "log": str(log_path),
        "mode": "desktop",
        "hotkey": hotkey,
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    atomic_write_json(_desktop_job_path(settings), job)
    return job


def desktop_assistant_status(settings: Settings) -> dict[str, Any]:
    job = read_json(_desktop_job_path(settings), {}) or {}
    state = read_json(settings.data_dir / "desktop_state.json", {}) or {}
    pid = _alive_desktop_pid(settings, job, state)
    if pid is not None and not job.get("pid"):
        job = dict(job)
        job["pid"] = pid
    if pid is not None and not job.get("hotkey"):
        job = dict(job)
        job["hotkey"] = state.get("hotkey") or "ctrl+alt+c"
    if pid is not None and not job.get("log"):
        job = dict(job)
        job["log"] = str(_logs_dir(settings) / "desktop.log")
    return {
        "alive": pid is not None,
        "job": job,
        "state": state,
        "log": job.get("log", ""),
    }


def stop_desktop_assistant(settings: Settings) -> bool:
    job = read_json(_desktop_job_path(settings), {}) or {}
    state = read_json(settings.data_dir / "desktop_state.json", {}) or {}
    pid = _alive_desktop_pid(settings, job, state)
    if not pid:
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            os.kill(int(pid), 15)
        try:
            _desktop_job_path(settings).unlink(missing_ok=True)
            (settings.data_dir / "run" / "desktop.pid").unlink(missing_ok=True)
        except OSError:
            pass
        return True
    except Exception:
        return False



def start_live_job(
    settings: Settings,
    *,
    subject: str = "Go",
    chunk_seconds: float = 90.0,
    device: str | None = None,
    out_dir: str | Path | None = None,
    scenario: str | None = None,
) -> dict[str, Any]:
    """Start the loopback listener as a subprocess.

    A subprocess is not an architectural preference: soundcard + whisper hold a
    native audio handle, and a Streamlit rerun must not tear that down. The
    child writes chunk_*.txt and live_state.json; the UI only reads files.
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    session_id = f"live_{stamp}"
    out = Path(out_dir) if out_dir else settings.data_dir / "live" / session_id
    out.mkdir(parents=True, exist_ok=True)
    stop_file = out / "STOP"
    if stop_file.exists():
        stop_file.unlink()

    log_path = _logs_dir(settings) / f"{session_id}.log"
    args = [
        sys.executable,
        "-m",
        "classmate.cli",
        "live",
        "--subject",
        str(subject),
        "--chunk",
        str(float(chunk_seconds)),
        "--out",
        str(out),
        "--stop-file",
        str(stop_file),
    ]
    if device:
        args += ["--device", str(device)]
    if scenario:
        args += ["--scenario", str(scenario)]

    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            args,
            cwd=str(settings.root),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=creationflags,
            start_new_session=(os.name != "nt"),
        )

    job = {
        "run_id": session_id,
        "pid": proc.pid,
        "log": str(log_path),
        "out_dir": str(out),
        "stop_file": str(stop_file),
        "subject": str(subject),
        "scenario": str(scenario or "course"),
        "chunk_seconds": float(chunk_seconds),
        "mode": "live",
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    atomic_write_json(out / "job.json", job)
    atomic_write_json(_jobs_dir(settings) / f"{session_id}.json", job)
    return job


def get_live_job(out_dir: str | Path) -> dict[str, Any]:
    return read_json(Path(out_dir) / "job.json", {}) or {}


def live_status(settings: Settings, out_dir: str | Path) -> dict[str, Any]:
    """Everything the live panel needs, read from disk."""
    out = Path(out_dir)
    state = read_json(out / "live_state.json", {}) or {}
    job = get_live_job(out)
    chunks = sorted(out.glob("chunk_*.txt"), key=lambda p: p.name)
    latest = ""
    if chunks:
        try:
            latest = chunks[-1].read_text(encoding="utf-8").strip()
        except OSError:
            latest = ""
    alive = _pid_alive(job.get("pid")) if job else False
    note_job = read_json(out / "note_job.json", {}) or {}
    note_alive = _pid_alive(note_job.get("pid")) if note_job else False
    status = str(state.get("status") or "")
    if not status:
        status = "running" if alive else ("unknown" if not job else "stopped")
    if status == "running" and not alive:
        # The child died before it could write a final state. Do not keep the
        # red dot on: show the log tail instead.
        status = "error" if _last_error_line(read_log_tail(job.get("log", ""))) else "stopped"

    note = out / "note.md"
    patches = out / "patches.md"
    transcript = ""
    for path in chunks:
        try:
            transcript += path.read_text(encoding="utf-8").strip() + "\n"
        except OSError:
            continue
    note_error = ""
    if note_job and not note_alive and not note.exists():
        note_error = _last_error_line(read_log_tail(note_job.get("log", "")))
    return {
        "out_dir": str(out),
        "status": status,
        "alive": alive,
        "job": job,
        "state": state,
        "chunks": len(chunks),
        "latest": latest,
        "transcript": transcript.strip(),
        "note": str(note) if note.exists() else "",
        "note_text": note.read_text(encoding="utf-8") if note.exists() else "",
        "note_building": note_alive,
        "note_error": note_error,
        "note_job": note_job,
        "patches": str(patches) if patches.exists() else "",
        "patches_text": patches.read_text(encoding="utf-8") if patches.exists() else "",
        "log": job.get("log", ""),
    }


def stop_live_job(out_dir: str | Path, *, note: bool = True) -> bool:
    """Ask the child to finish gracefully. Killing it would lose the last chunk.

    ``note=True`` (default) stops and then writes the note; ``note=False`` writes
    ``stop`` into the STOP file so the child only stops and keeps the chunks for
    a later ``live-note`` run.
    """
    out = Path(out_dir)
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / "STOP").write_text("note" if note else "stop", encoding="utf-8")
        return True
    except OSError:
        return False


def start_live_note_job(
    settings: Settings,
    *,
    out_dir: str | Path,
    subject: str = "旁听",
    scenario: str | None = None,
) -> dict[str, Any]:
    """Build the note from already-transcribed chunks in a background process."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    log_path = _logs_dir(settings) / f"live_note_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    args = [
        sys.executable,
        "-m",
        "classmate.cli",
        "live-note",
        "--out",
        str(out),
        "--subject",
        str(subject),
    ]
    if scenario:
        args += ["--scenario", str(scenario)]
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            args,
            cwd=str(settings.root),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=creationflags,
            start_new_session=(os.name != "nt"),
        )
    job = {
        "pid": proc.pid,
        "log": str(log_path),
        "out_dir": str(out),
        "subject": str(subject),
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    atomic_write_json(out / "note_job.json", job)
    return job

