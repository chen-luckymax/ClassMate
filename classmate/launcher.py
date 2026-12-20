"""One-click local web launcher for the desktop pet.

The pet is the single entry point: clicking "打开网页" ensures the local FastAPI
process is running (spawning it hidden when needed) and opens the new React SPA
served by that same process. Nothing here talks to the legacy Streamlit port.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .winproc import hidden_subprocess_kwargs

LOGGER = logging.getLogger(__name__)
DEFAULT_WEB_PORT = 8788
_SPAWN_LOCK = threading.Lock()
_ERRORS: dict[str, str] = {}
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_LOCK_STALE_SECONDS = 30.0


@dataclass(slots=True)
class WebOpenResult:
    """Outcome of one "open the web classroom" attempt."""

    ok: bool
    url: str = ""
    error: str = ""


def web_port() -> int:
    raw = os.environ.get("CLASSMATE_WEB_PORT", "").strip()
    try:
        port = int(raw) if raw else DEFAULT_WEB_PORT
    except ValueError:
        port = DEFAULT_WEB_PORT
    return port if 1 <= port <= 65535 else DEFAULT_WEB_PORT


def web_base_url(port: int | None = None) -> str:
    return f"http://127.0.0.1:{port or web_port()}"


def is_api_healthy(base_url: str | None = None, timeout: float = 0.6) -> bool:
    """Return True when the local API answers its loopback health probe."""
    url = f"{(base_url or web_base_url()).rstrip('/')}/api/v1/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            if int(getattr(response, "status", 200)) != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
        return isinstance(payload, dict) and str(payload.get("status") or "") in {"ok", "degraded"}
    except Exception:
        return False


def last_api_error(base_url: str | None = None) -> str:
    """Return the latest actionable failure reason for ``base_url``."""
    return _ERRORS.get((base_url or web_base_url()).rstrip("/"), "")


def _settings_paths(settings: Any) -> tuple[Path, Path]:
    root = Path(getattr(settings, "root", Path.cwd()))
    data = getattr(settings, "data_dir", None)
    if data is None:
        return root, root / "data"
    data_path = Path(data)
    try:
        root_resolved = root.resolve()
        if root_resolved != _PROJECT_ROOT.resolve():
            # Test/temp Settings(root=...) usually leaves the default data_dir
            # pointing at the real repo; keep that runtime state under root.
            data_path.resolve().relative_to(root_resolved)
    except (OSError, ValueError):
        data_path = root / "data"
    return root, data_path


def _runtime_files(settings: Any) -> dict[str, Path]:
    _, data_dir = _settings_paths(settings)
    run_dir = data_dir / "run"
    log_dir = data_dir / "logs"
    return {
        "run_dir": run_dir,
        "log_dir": log_dir,
        "pid": run_dir / "api_fast.pid",
        "lock": run_dir / "api_fast.lock",
        "out": log_dir / "api_fast.out.log",
        "err": log_dir / "api_fast.err.log",
    }


def _service_python(settings: Any) -> str:
    """Prefer the project virtualenv; the desktop pet itself may run elsewhere."""
    root = Path(getattr(settings, "root", Path.cwd()))
    candidates = (
        root / ".venv" / "Scripts" / "python.exe",
        root / ".venv" / "bin" / "python",
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _child_env(settings: Any) -> dict[str, str]:
    env = dict(os.environ)
    root = getattr(settings, "root", None)
    data_dir = getattr(settings, "data_dir", None)
    if root:
        env["CLASSMATE_HOME"] = str(root)
    if data_dir:
        env["CLASSMATE_DATA_DIR"] = str(data_dir)
    return env


def _spawn_api(settings: Any, port: int) -> subprocess.Popen:
    root, data_dir = _settings_paths(settings)
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout = open(log_dir / "api_fast.out.log", "ab")
    stderr = open(log_dir / "api_fast.err.log", "ab")
    kwargs: dict[str, Any] = {
        "cwd": str(root),
        "env": _child_env(settings),
        "stdout": stdout,
        "stderr": stderr,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs.update(
            hidden_subprocess_kwargs(
                extra_flags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        )
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(
            [_service_python(settings), "-m", "classmate.api_fast", "--port", str(port)],
            **kwargs,
        )
    finally:
        stdout.close()
        stderr.close()


def _tail(path: Path, limit: int = 260) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - limit * 4))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tail = " | ".join(lines[-3:])
    return tail[-limit:]


def _failure_message(settings: Any, code: int | None = None) -> str:
    files = _runtime_files(settings)
    tail = _tail(files["err"])
    if code is not None:
        detail = f"本地服务启动失败（退出码 {code}）"
    else:
        detail = "本地服务启动超时"
    if tail:
        return f"{detail}：{tail}"
    return f"{detail}，详情看 {files['err']}"


def _acquire_lock(lock_path: Path, wait_seconds: float) -> tuple[bool, bool]:
    """Return ``(acquired, waited)`` for the cross-process launch lock."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.5, min(float(wait_seconds), 8.0))
    waited = False
    while time.monotonic() < deadline:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            finally:
                os.close(fd)
            return True, waited
        except FileExistsError:
            waited = True
            try:
                if time.time() - lock_path.stat().st_mtime > _LOCK_STALE_SECONDS:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            time.sleep(0.15)
        except OSError:
            return False, waited
    return False, waited


def _release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _record_pid(settings: Any, process: Any) -> None:
    pid = getattr(process, "pid", None)
    if not pid:
        return
    try:
        files = _runtime_files(settings)
        files["run_dir"].mkdir(parents=True, exist_ok=True)
        files["pid"].write_text(str(pid), encoding="utf-8")
    except OSError:
        pass


def _clear_pid(settings: Any, process: Any = None) -> None:
    try:
        files = _runtime_files(settings)
        if process is not None and getattr(process, "pid", None):
            try:
                if files["pid"].read_text(encoding="utf-8").strip() != str(process.pid):
                    return
            except OSError:
                pass
        files["pid"].unlink(missing_ok=True)
    except OSError:
        pass


def ensure_api_running(
    settings: Any,
    *,
    port: int | None = None,
    wait_seconds: float = 12.0,
) -> tuple[bool, str]:
    """Return ``(ready, base_url)``, starting the hidden local API at most once.

    The health probe is checked before any lock so an already-running API is
    reused. A cross-process lock file prevents two pet/window launches from
    spawning duplicate servers on the same port at the same moment.
    """
    active_port = port or web_port()
    base = web_base_url(active_port)
    if is_api_healthy(base):
        _ERRORS.pop(base, None)
        return True, base
    with _SPAWN_LOCK:
        if is_api_healthy(base):
            _ERRORS.pop(base, None)
            return True, base
        files = _runtime_files(settings)
        lock_path = files["lock"]
        acquired, waited = _acquire_lock(lock_path, wait_seconds)
        if not acquired:
            _ERRORS[base] = "另一个启动任务仍在进行，请稍后重试"
            return False, base
        process = None
        try:
            if waited and is_api_healthy(base):
                _ERRORS.pop(base, None)
                return True, base
            try:
                process = _spawn_api(settings, active_port)
            except OSError as exc:
                LOGGER.warning("could not start local API: %s", exc)
                _ERRORS[base] = f"无法启动本地服务：{exc}"
                return False, base
            _record_pid(settings, process)
            deadline = time.monotonic() + max(0.5, float(wait_seconds))
            while time.monotonic() < deadline:
                if is_api_healthy(base, timeout=0.35):
                    _ERRORS.pop(base, None)
                    return True, base
                code = process.poll()
                if code is not None:
                    break
                time.sleep(0.2)
            code = process.poll()
            _ERRORS[base] = _failure_message(settings, code)
            _clear_pid(settings, process)
            LOGGER.warning("local API did not become healthy on %s (exit=%s)", base, code)
            return False, base
        finally:
            _release_lock(lock_path)


def _web_dist_index(settings: Any) -> Path:
    override = os.environ.get("CLASSMATE_WEB_DIST", "").strip()
    if override:
        return Path(override).expanduser() / "index.html"
    root = Path(getattr(settings, "root", Path.cwd()))
    return root / "web" / "dist" / "index.html"


def build_web_url(base_url: str, *, run_id: str | None = None, t: float | None = None) -> str:
    base = base_url.rstrip("/") + "/"
    params: dict[str, str] = {}
    if run_id:
        params["run"] = str(run_id)
    if t is not None:
        try:
            seconds = max(0.0, float(t))
        except (TypeError, ValueError):
            seconds = 0.0
        params["t"] = str(int(seconds))
    if not params:
        return base
    return f"{base}?{urllib.parse.urlencode(params)}"


def open_web_result(
    settings: Any,
    *,
    run_id: str | None = None,
    t: float | None = None,
    port: int | None = None,
    wait_seconds: float = 12.0,
) -> WebOpenResult:
    """Ensure the API + built SPA are ready and open the classroom URL."""
    if getattr(settings, "root", None) is not None and not _web_dist_index(settings).is_file():
        return WebOpenResult(False, "", "前端还没构建：在 web 目录运行 npm run build")
    ready, base = ensure_api_running(settings, port=port, wait_seconds=wait_seconds)
    if not ready:
        return WebOpenResult(False, base, last_api_error(base) or "本地服务没有启动")
    url = build_web_url(base, run_id=run_id, t=t)
    try:
        if not bool(webbrowser.open(url)):
            return WebOpenResult(False, url, f"浏览器没有响应，请手动打开 {url}")
    except Exception as exc:
        LOGGER.exception("could not open browser for %s", url)
        return WebOpenResult(False, url, f"无法打开系统浏览器：{exc}")
    return WebOpenResult(True, url)


def open_web(
    settings: Any,
    *,
    run_id: str | None = None,
    t: float | None = None,
    port: int | None = None,
    wait_seconds: float = 12.0,
) -> bool:
    """Ensure the local API is up and open the new React SPA in the browser."""
    return open_web_result(
        settings,
        run_id=run_id,
        t=t,
        port=port,
        wait_seconds=wait_seconds,
    ).ok