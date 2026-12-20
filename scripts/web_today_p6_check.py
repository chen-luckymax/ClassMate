"""P6-D today page self-check: zero-progress copy, empty state, neutral address.

Run from the repo root after the web build:
    .venv/Scripts/python.exe scripts/web_today_p6_check.py

Each scenario starts an isolated API on a free port with its own temp data dir
(the production 8788 service is untouched), then drives headless Chrome over
CDP at 1440x900 against the built SPA in ``web/dist``.

Captures:
  - today-p6-empty.png   : no courses; guide steps + real import actions
  - today-p6-zero.png     : position=0, duration=267, progress=0
  - today-p6-partial.png : 25% progress, remaining copy

Artifact: artifacts/self-check/latest/web-today-p6.json
"""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database

TOKEN = "p6-today-check-token"
OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"

CHROME_CANDIDATES = (
    os.environ.get("CHROME_PATH", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe",
)

SNAPSHOT_JS = r"""
(() => {
  const text = document.body.innerText || '';
  const buttons = [...document.querySelectorAll('button')].map(b => (b.innerText || '').trim());
  const statStrip = document.querySelector('.stat-strip');
  const guideList = document.querySelector('.guide-list');
  const fill = document.querySelector('.progress-fill');
  return JSON.stringify({
    text,
    buttons,
    hasStatStrip: !!statStrip,
    statText: statStrip ? statStrip.innerText.replace(/\s+/g, ' ') : '',
    hasGuideList: !!guideList,
    hasShelfGrid: !!document.querySelector('.shelf-grid'),
    fillWidth: fill ? fill.style.width : '',
  });
})()
"""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _seed_run(settings: Settings, run_id: str, duration: float, position: float, title: str) -> None:
    folder = Path(settings.data_dir) / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": title, "duration": duration, "sections": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n", encoding="utf-8")
    (folder / "ui_state.json").write_text(
        json.dumps({"t": position, "updated_at": "2026-12-19T10:00:00", "source": "ui", "playing": False}),
        encoding="utf-8",
    )


def _start_api() -> tuple[Any, Any, str, Settings]:
    os.environ["CLASSMATE_WEB_DIST"] = str(ROOT / "web" / "dist")
    tmp = Path(tempfile.mkdtemp(prefix="p6-today-api-"))
    settings = Settings(root=tmp, data_dir=tmp / "data")
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False)

    import uvicorn

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="on", log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/v1/health", timeout=2):
                break
        except Exception:
            time.sleep(0.2)
    return app, server, base_url, settings


def _pick_chrome() -> Path | None:
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


class _Cdp:
    """Minimal sync CDP client over the browser-level WebSocket."""

    def __init__(self, ws_url: str):
        from websockets.sync.client import connect

        self.ws = connect(ws_url, max_size=8 * 1024 * 1024, legacy=True)
        self._id = 0

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass

    def _call(self, method: str, params: dict[str, Any] | None = None, session_id: str | None = None) -> dict[str, Any]:
        self._id += 1
        mid = self._id
        message: dict[str, Any] = {"id": mid, "method": method, "params": params or {}}
        if session_id:
            message["sessionId"] = session_id
        self.ws.send(json.dumps(message))
        while True:
            data = json.loads(self.ws.recv())
            if data.get("id") == mid:
                if "error" in data:
                    raise RuntimeError(f"CDP {method}: {data['error']}")
                return data.get("result", {})

    def open_target(self, url: str) -> tuple[str, str]:
        target = self._call("Target.createTarget", {"url": url})
        target_id = target["targetId"]
        attached = self._call("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        return target_id, attached["sessionId"]

    def eval(self, session_id: str, expression: str) -> Any:
        result = self._call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            session_id=session_id,
        )
        return result.get("result", {}).get("value")

    def screenshot(self, session_id: str) -> bytes:
        result = self._call("Page.captureScreenshot", {"format": "png"}, session_id=session_id)
        return base64.b64decode(result["data"])


def _launch_chrome(debug_port: int, profile: Path) -> subprocess.Popen[Any]:
    exe = _pick_chrome()
    if exe is None:
        raise RuntimeError("未找到 Chrome for Testing 或本机 Chrome")
    return subprocess.Popen(
        [
            str(exe),
            f"--remote-debugging-port={debug_port}",
            f"--user-data-dir={profile}",
            "--headless=new",
            "--no-first-run",
            "--disable-gpu",
            "--hide-scrollbars",
            "--window-size=1440,900",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _open_browser(base_url: str) -> tuple[_Cdp, str, subprocess.Popen[Any]]:
    debug_port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="p6-today-profile-"))
    proc = _launch_chrome(debug_port, profile)
    version: dict[str, Any] | None = None
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/version", timeout=2) as resp:
                version = json.loads(resp.read().decode("utf-8"))
            break
        except Exception:
            time.sleep(0.4)
    if version is None:
        raise RuntimeError("Chrome 调试端口未就绪")
    cdp = _Cdp(version["webSocketDebuggerUrl"])
    _, session_id = cdp.open_target(base_url)
    cdp._call("Page.enable", session_id=session_id)
    return cdp, session_id, proc


def _close_browser(cdp: _Cdp, proc: subprocess.Popen[Any]) -> None:
    cdp.close()
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


def _wait_page(cdp: _Cdp, session_id: str, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        raw = cdp.eval(session_id, SNAPSHOT_JS)
        last = json.loads(raw) if isinstance(raw, str) else {}
        text = last.get("text", "")
        if len(text) > 20 and "正在加载" not in text:
            return last
        time.sleep(0.4)
    return last


def _check_empty(snapshot: dict[str, Any]) -> list[str]:
    text = snapshot["text"]
    failures: list[str] = []
    if "同学" in text:
        failures.append("空态页面仍出现“同学”")
    if snapshot["hasStatStrip"]:
        failures.append("空态仍渲染 0/0/0 stat-strip")
    if "0 / 3" in text:
        failures.append("空态仍显示“0 / 3 完成”")
    if snapshot["hasShelfGrid"]:
        failures.append("空态仍渲染课程书架")
    buttons = snapshot["buttons"]
    if "导入第一节课" not in buttons:
        failures.append("缺少主按钮「导入第一节课」")
    if "看一段视频" not in buttons:
        failures.append("缺少次按钮「看一段视频」")
    if not snapshot["hasGuideList"]:
        failures.append("空态缺少三步使用引导")
    return failures


def _check_zero(snapshot: dict[str, Any]) -> list[str]:
    text = snapshot["text"]
    failures: list[str] = []
    if "还没开始" not in text:
        failures.append("零进度未显示“还没开始”")
    if "约 4 分 27 秒" not in text:
        failures.append("零进度未显示“约 4 分 27 秒”")
    if "已学 · 还剩约" in text:
        failures.append("零进度出现矛盾文案“已学 · 还剩约”")
    if snapshot["fillWidth"] != "0%":
        failures.append(f"零进度进度条宽度不是 0%：{snapshot['fillWidth']!r}")
    return failures


def _check_partial(snapshot: dict[str, Any]) -> list[str]:
    text = snapshot["text"]
    failures: list[str] = []
    if "已学 25% · 还剩" not in text:
        failures.append("有进度未显示“已学 25% · 还剩”")
    return failures


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    scenarios: dict[str, Any] = {}
    failures: list[str] = []

    # Scenario 1: empty state (no seeded runs).
    _, server, base_url, _settings = _start_api()
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url)
        snapshot = _wait_page(cdp, session_id)
        scenario_failures = _check_empty(snapshot)
        shot = OUT_DIR / "today-p6-empty.png"
        shot.write_bytes(cdp.screenshot(session_id))
        scenarios["empty"] = {
            "passed": not scenario_failures,
            "checks": {
                "no_address_label": "同学" not in snapshot["text"],
                "no_stat_strip": not snapshot["hasStatStrip"],
                "no_zero_plan_count": "0 / 3" not in snapshot["text"],
                "no_shelf_grid": not snapshot["hasShelfGrid"],
                "has_import_action": "导入第一节课" in snapshot["buttons"],
                "has_sample_action": "看一段视频" in snapshot["buttons"],
                "has_guide_steps": snapshot["hasGuideList"],
            },
            "screenshot": str(shot),
            "text": snapshot["text"],
        }
        failures.extend(f"[empty] {item}" for item in scenario_failures)
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
        server.should_exit = True

    # Scenario 2: zero progress run.
    _, server, base_url, settings = _start_api()
    _seed_run(settings, "run_zero", duration=267.0, position=0.0, title="还没开始的一节")
    cdp, proc = None, None
    try:
        cdp, session_id, proc = _open_browser(base_url)
        snapshot = _wait_page(cdp, session_id)
        scenario_failures = _check_zero(snapshot)
        shot = OUT_DIR / "today-p6-zero.png"
        shot.write_bytes(cdp.screenshot(session_id))
        scenarios["zero"] = {
            "passed": not scenario_failures,
            "checks": {
                "has_not_started": "还没开始" in snapshot["text"],
                "has_duration": "约 4 分 27 秒" in snapshot["text"],
                "no_remaining_copy": "已学 · 还剩约" not in snapshot["text"],
                "fill_zero": snapshot["fillWidth"] == "0%",
            },
            "screenshot": str(shot),
            "text": snapshot["text"],
        }
        failures.extend(f"[zero] {item}" for item in scenario_failures)
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
        server.should_exit = True

    # Scenario 3: partial progress run (optional but covered).
    _, server, base_url, settings = _start_api()
    _seed_run(settings, "run_partial", duration=200.0, position=50.0, title="听了一半")
    cdp, proc = None, None
    try:
        cdp, session_id, proc = _open_browser(base_url)
        snapshot = _wait_page(cdp, session_id)
        scenario_failures = _check_partial(snapshot)
        shot = OUT_DIR / "today-p6-partial.png"
        shot.write_bytes(cdp.screenshot(session_id))
        scenarios["partial"] = {
            "passed": not scenario_failures,
            "checks": {"has_progress_remaining": "已学 25% · 还剩" in snapshot["text"]},
            "screenshot": str(shot),
            "text": snapshot["text"],
        }
        failures.extend(f"[partial] {item}" for item in scenario_failures)
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
        server.should_exit = True

    report = {
        "run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "viewport": {"width": 1440, "height": 900},
        "web_dist": str(ROOT / "web" / "dist"),
        "scenarios": scenarios,
        "failures": failures,
        "ok": not failures,
    }
    (OUT_DIR / "web-today-p6.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if failures:
        print("自测失败：")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(json.dumps({"ok": True, "artifact_dir": str(OUT_DIR)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
