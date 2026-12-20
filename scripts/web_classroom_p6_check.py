"""P6-A web classroom companion self-check: information-architecture gate.

Run from the repo root (after the organizer has built ``web/dist``):

    .venv/Scripts/python.exe scripts/web_classroom_p6_check.py

What it does:
1. Starts an isolated API on a free port with a temp data dir and a seeded
   subtitle run; the production 8788 service is untouched. A deterministic
   fake generator returns an over-long answer so both the long-answer fold and
   the L1 retry/trim contract are exercised end to end.
2. Drives a real Chrome (for Testing / local Chrome) over CDP with the same
   1440-wide layout as the baseline screenshot (window 1440x1000 -> 1422x848
   content viewport), opens the seeded classroom, clicks a subtitle cue to
   form a focus, then:
   - screenshots ``artifacts/self-check/latest/classroom-p6-default.png``;
   - measures the ``.chat-log`` visible height and counts visible interactive
     controls inside ``.companion`` (excluding anything inside ``.msg``), in
     both the no-focus and focus scenes;
   - records every ``/api/v1/explanations/stream`` request body to verify the
     SSE contract (run/playhead/concept/focus_text/level/strategy/source_kind/
     history) is preserved.
3. Sends one follow-up via the latest answer's action row ("一句话说", which
   requests level=L1), asserts the answer is <=80 chars and <=2 sentences, and
   screenshots ``artifacts/self-check/latest/classroom-p6-answer.png``.
4. Writes the measured evidence to ``artifacts/self-check/latest/classroom-p6.json``.

Note: this script does not run ``npm run build`` and does not write to
``web/dist``; the organizer builds once before this gate runs.
"""

from __future__ import annotations

import base64
import json
import os
import re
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

RUN_ID = "p6_web_classroom"
TOKEN = "p6-classroom-check-token"

SUBTITLE_CUES = [
    {"start": 0.0, "end": 4.0, "text": "结构体 tag 用来标记类型"},
    {"start": 4.0, "end": 9.0, "text": "Marshal 把结构体序列化成 JSON"},
]

CHROME_CANDIDATES = [
    r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]

# Gate thresholds (mirrors the P6 acceptance record).
CHAT_LOG_MIN_HEIGHT_PX = 380
MAX_CONTROLS_PER_SCENE = 8
L1_MAX_CHARS = 80
L1_MAX_SENTENCES = 2


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _make_settings(tmp: Path) -> Settings:
    return Settings(root=tmp, data_dir=tmp / "data")


def _seed_subtitle_run(settings: Settings) -> None:
    folder = Path(settings.data_dir) / "videos" / RUN_ID
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "P6 课堂陪学联调", "duration": 12.0, "sections": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\nP6 字幕分段与陪学动作联调用。\n", encoding="utf-8")
    (folder / "subtitle.json").write_text(
        json.dumps({"cues": SUBTITLE_CUES}, ensure_ascii=False),
        encoding="utf-8",
    )


def _start_api(settings: Settings, token: str) -> tuple[Any, Any, list[dict[str, Any]]]:
    import uvicorn

    from classmate.api_fast import app as app_module

    os.environ["CLASSMATE_WEB_DIST"] = str(ROOT / "web" / "dist")
    db = Database(Path(settings.data_dir) / "classmate.db")
    long_answer = "。".join(
        f"要点{i}：这句话用来验证长回答默认折叠与展开收起，内容故意写得比较长，确保超过七行显示区域"
        for i in range(1, 7)
    )

    def _fake_builder(_settings: Any):
        def _generate(_prompt: str) -> str:
            return long_answer

        return _generate

    original_builder = app_module.build_llm_generator
    app_module.build_llm_generator = _fake_builder
    try:
        app = create_app(settings, db, token=token, auto_import=False)
    finally:
        app_module.build_llm_generator = original_builder
    hits: list[dict[str, Any]] = []

    @app.middleware("http")
    async def _body_recorder(request: Any, call_next: Any) -> Any:
        if request.method == "POST" and request.url.path == "/api/v1/explanations/stream":
            body = await request.body()
            try:
                hits.append({"body": json.loads(body or b"{}")})
            except Exception:
                hits.append({"body": None})
        return await call_next(request)

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="on", log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.monotonic() + 20.0
    base_url = f"http://127.0.0.1:{port}"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/v1/notes/{RUN_ID}", timeout=2):
                break
        except urllib.error.HTTPError:
            break
        except Exception:
            time.sleep(0.2)
    return app, server, hits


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

    def eval(self, session_id: str, expression: str, await_promise: bool = True) -> Any:
        result = self._call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": await_promise},
            session_id=session_id,
        )
        return result.get("result", {}).get("value")

    def screenshot(self, session_id: str) -> bytes:
        result = self._call("Page.captureScreenshot", {"format": "png"}, session_id=session_id)
        return base64.b64decode(result["data"])


def _pick_chrome() -> Path | None:
    for candidate in CHROME_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return path
    return None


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
            "--window-size=1440,1000",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _wait_for(cdp: _Cdp, session_id: str, selector: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        present = cdp.eval(session_id, f"!!document.querySelector({json.dumps(selector)})")
        if present:
            return
        time.sleep(0.4)
    raise RuntimeError(f"等待元素超时：{selector}")


def _wait_for_absent(cdp: _Cdp, session_id: str, selector: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        present = cdp.eval(session_id, f"!!document.querySelector({json.dumps(selector)})")
        if not present:
            return
        time.sleep(0.3)
    raise RuntimeError(f"等待元素消失超时：{selector}")


_CONTROL_JS = """
(() => {
  const companion = document.querySelector('.companion');
  if (!companion) return { present: false, count: 0, visible: [] };
  const nodes = [...companion.querySelectorAll('button, input, textarea, select, a[href]')];
  const visible = nodes.filter((el) => {
    if (el.closest('.msg')) return false;
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 &&
      style.visibility !== 'hidden' && style.display !== 'none' && !el.disabled;
  });
  return { present: true, count: visible.length,
    visible: visible.map((el) => (el.className || el.tagName).toString()) };
})()
"""

_CHAT_LOG_JS = """
(() => {
  const el = document.querySelector('.chat-log');
  return el ? Math.round(el.getBoundingClientRect().height * 10) / 10 : null;
})()
"""

_LAST_PET_TEXT_JS = """
(() => {
  const nodes = [...document.querySelectorAll('.msg.pet .msg-text')];
  const last = nodes[nodes.length - 1];
  return last ? (last.textContent || '').trim() : '';
})()
"""


def _measure_controls(cdp: _Cdp, session_id: str) -> dict[str, Any]:
    return cdp.eval(session_id, _CONTROL_JS) or {"present": False, "count": 0, "visible": []}


def _chat_log_height(cdp: _Cdp, session_id: str) -> float | None:
    return cdp.eval(session_id, _CHAT_LOG_JS)


def _last_pet_text(cdp: _Cdp, session_id: str) -> str:
    return cdp.eval(session_id, _LAST_PET_TEXT_JS) or ""


def _wait_body(hits: list[dict[str, Any]], before: int, timeout: float = 10.0) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(hits) > before:
            return hits[-1]["body"]
        time.sleep(0.3)
    return None


def _wait_answer(cdp: _Cdp, session_id: str, hits: list[dict[str, Any]], before: int, timeout: float = 20.0) -> tuple[str, dict[str, Any] | None]:
    deadline = time.monotonic() + timeout
    body: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        body = _wait_body(hits, before, timeout=2.0)
        text = _last_pet_text(cdp, session_id)
        stop = cdp.eval(session_id, "!!document.querySelector('.stop-btn')")
        if text and not stop and body is not None:
            return text, body
        time.sleep(0.3)
    return _last_pet_text(cdp, session_id), body


def _submit_question(cdp: _Cdp, session_id: str, text: str) -> None:
    cdp.eval(
        session_id,
        f"""
(() => {{
  const input = document.querySelector('.input-row input');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  setter.call(input, {json.dumps(text)});
  input.dispatchEvent(new Event('input', {{ bubbles: true }}));
  document.querySelector('.send-btn')?.click();
}})()
""",
    )


def _click_action(cdp: _Cdp, session_id: str, label: str) -> bool:
    return bool(
        cdp.eval(
            session_id,
            f"""
(() => {{
  const btn = [...document.querySelectorAll('.action-btn')]
    .find((el) => (el.textContent || '').trim() === {json.dumps(label)});
  if (btn) {{ btn.click(); return true; }}
  return false;
}})()
""",
        )
    )


def _sentence_count(text: str) -> int:
    parts = [part for part in re.split(r"[。！？!?；;]", text) if part.strip()]
    return len(parts)


def _char_count(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _open_browser(base_url: str, run_id: str) -> tuple[_Cdp, str, subprocess.Popen[Any]]:
    debug_port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="p6-classroom-profile-"))
    proc = _launch_chrome(debug_port, profile)
    version = None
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
    _, session_id = cdp.open_target(f"{base_url}/?run={run_id}")
    cdp._call("Page.enable", session_id=session_id)
    return cdp, session_id, proc


def _close_browser(cdp: _Cdp, proc: subprocess.Popen[Any]) -> None:
    cdp.close()
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


def _walk(base_url: str, hits: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    evidence: dict[str, Any] = {"steps": [], "uncovered": []}
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url, RUN_ID)
        _wait_for(cdp, session_id, ".paper")
        _wait_for(cdp, session_id, ".cue-item")

        # Scene 1: no focus yet.
        no_focus = _measure_controls(cdp, session_id)
        evidence["controls_no_focus"] = no_focus
        evidence["chat_log_height_px"] = _chat_log_height(cdp, session_id)
        evidence["steps"].append(f"课堂加载，无焦点场景控件数 {no_focus['count']}")

        # Click a subtitle cue to form a focus.
        cue_text = cdp.eval(session_id, "document.querySelector('.cue-text')?.textContent?.trim() || ''")
        cdp.eval(session_id, "document.querySelector('.cue-item')?.click()")
        _wait_for(cdp, session_id, ".focus-chip-text")
        time.sleep(0.4)
        focus_text = cdp.eval(session_id, "document.querySelector('.focus-chip-text')?.textContent?.trim() || ''")
        active_source = cdp.eval(
            session_id,
            "document.querySelector('.focus-badge')?.textContent?.trim() || ''",
        )
        focus_scene = _measure_controls(cdp, session_id)
        evidence["controls_focus"] = focus_scene
        evidence["focus"] = {"cue_text": cue_text, "chip_text": focus_text, "source": active_source}
        evidence["steps"].append(f"已点字幕形成焦点：{focus_text}（来源 {active_source}）")

        default_png = out_dir / "classroom-p6-default.png"
        default_png.parent.mkdir(parents=True, exist_ok=True)
        default_png.write_bytes(cdp.screenshot(session_id))
        evidence["screenshot_default"] = str(default_png)

        # First exchange: plain question from the input box.
        before_first = len(hits)
        _submit_question(cdp, session_id, "这句在讲什么？")
        first_text, first_body = _wait_answer(cdp, session_id, hits, before_first)
        evidence["first_answer"] = {"text": first_text, "body": first_body}
        evidence["steps"].append("已提交第一次发问，记录请求体与回答")

        # Long answer must be folded to 7 lines with a working 显示全部/收起 toggle.
        fold = cdp.eval(
            session_id,
            """
(() => {
  const text = [...document.querySelectorAll('.msg.pet .msg-text')].pop();
  const toggle = [...document.querySelectorAll('.msg-toggle')].pop();
  if (!text || !toggle) return { present: false };
  const before = { clamped: text.classList.contains('clamped'), label: toggle.textContent.trim() };
  toggle.click();
  return { present: true, before };
})()
""",
        )
        time.sleep(0.25)
        expanded = cdp.eval(
            session_id,
            """
(() => {
  const text = [...document.querySelectorAll('.msg.pet .msg-text')].pop();
  const toggle = [...document.querySelectorAll('.msg-toggle')].pop();
  return text && toggle ? { clamped: text.classList.contains('clamped'), label: toggle.textContent.trim() } : null;
})()
""",
        )
        cdp.eval(session_id, "[...document.querySelectorAll('.msg-toggle')].pop()?.click()")
        time.sleep(0.25)
        collapsed_again = cdp.eval(
            session_id,
            """
(() => {
  const text = [...document.querySelectorAll('.msg.pet .msg-text')].pop();
  const toggle = [...document.querySelectorAll('.msg-toggle')].pop();
  return text && toggle ? { clamped: text.classList.contains('clamped'), label: toggle.textContent.trim() } : null;
})()
""",
        )
        evidence["long_answer_fold"] = {
            "present": bool(fold and fold.get("present")),
            "before": fold.get("before") if isinstance(fold, dict) else None,
            "expanded": expanded,
            "collapsed_again": collapsed_again,
        }
        evidence["steps"].append("已验证长回答默认折叠 7 行，显示全部/收起可反复切换")

        # Follow-up through the latest answer's action row -> level L1.
        before_second = len(hits)
        clicked = _click_action(cdp, session_id, "一句话说")
        evidence["action_clicked"] = clicked
        if not clicked:
            raise RuntimeError("未找到「一句话说」下一手动作按钮")
        second_text, second_body = _wait_answer(cdp, session_id, hits, before_second)
        evidence["second_answer"] = {
            "text": second_text,
            "chars": _char_count(second_text),
            "sentences": _sentence_count(second_text),
            "body": second_body,
        }
        evidence["steps"].append("已点击「一句话说」，记录 L1 请求体与回答")

        answer_png = out_dir / "classroom-p6-answer.png"
        answer_png.write_bytes(cdp.screenshot(session_id))
        evidence["screenshot_answer"] = str(answer_png)
        evidence["uncovered"].append("圈选画面 OCR 回填路径在本轮未逐项点击验证（复用 P2 脚本覆盖）")
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
    return evidence


def _check_body_contract(body: dict[str, Any] | None, label: str) -> list[str]:
    failures: list[str] = []
    if body is None:
        failures.append(f"{label}：未捕获到请求体")
        return failures
    for field in ("media_id", "playhead", "concept", "focus_text", "level", "strategy", "source_kind", "history"):
        if field not in body:
            failures.append(f"{label}：请求体缺少字段 {field}")
    return failures


def main() -> int:
    out_dir = ROOT / "artifacts" / "self-check" / "latest"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="p6-classroom-api-"))
    settings = _make_settings(tmp)
    _seed_subtitle_run(settings)
    _app, server, hits = _start_api(settings, TOKEN)
    base_url = f"http://127.0.0.1:{server.config.port}"

    evidence = _walk(base_url, hits, out_dir)

    report: dict[str, Any] = {
        "run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base_url": base_url,
        "run_id": RUN_ID,
        "chat_log_height_px": evidence.get("chat_log_height_px"),
        "controls_no_focus": evidence.get("controls_no_focus"),
        "controls_focus": evidence.get("controls_focus"),
        "focus": evidence.get("focus"),
        "first_answer": evidence.get("first_answer"),
        "long_answer_fold": evidence.get("long_answer_fold"),
        "second_answer": evidence.get("second_answer"),
        "screenshots": {
            "default": evidence.get("screenshot_default"),
            "answer": evidence.get("screenshot_answer"),
        },
        "steps": evidence.get("steps"),
        "uncovered": evidence.get("uncovered"),
    }

    failures: list[str] = []
    height = report["chat_log_height_px"]
    if height is None or height < CHAT_LOG_MIN_HEIGHT_PX:
        failures.append(f"聊天区高度 {height}px，应 >= {CHAT_LOG_MIN_HEIGHT_PX}px")
    for scene in ("controls_no_focus", "controls_focus"):
        count = (report[scene] or {}).get("count")
        if count is None or count > MAX_CONTROLS_PER_SCENE:
            failures.append(f"{scene} 控件数 {count}，应 <= {MAX_CONTROLS_PER_SCENE}")

    first_body = (report["first_answer"] or {}).get("body")
    second_body = (report["second_answer"] or {}).get("body")
    failures.extend(_check_body_contract(first_body, "第一次发问"))
    failures.extend(_check_body_contract(second_body, "L1 追问"))

    fold = report.get("long_answer_fold") or {}
    before_fold = fold.get("before") or {}
    expanded_fold = fold.get("expanded") or {}
    again_fold = fold.get("collapsed_again") or {}
    if not fold.get("present"):
        failures.append("长回答未显示折叠按钮")
    elif not (
        before_fold.get("clamped") is True
        and before_fold.get("label") == "显示全部"
        and expanded_fold.get("clamped") is False
        and expanded_fold.get("label") == "收起"
        and again_fold.get("clamped") is True
        and again_fold.get("label") == "显示全部"
    ):
        failures.append(f"长回答折叠交互不符合预期：{fold}")

    if second_body is not None:
        if second_body.get("level") != "L1":
            failures.append(f"L1 追问请求体 level={second_body.get('level')!r}，应为 L1")
    answer = report["second_answer"] or {}
    if answer.get("chars", 0) > L1_MAX_CHARS:
        failures.append(f"L1 回答 {answer.get('chars')} 字，应 <= {L1_MAX_CHARS} 字")
    if answer.get("sentences", 0) > L1_MAX_SENTENCES:
        failures.append(f"L1 回答 {answer.get('sentences')} 句，应 <= {L1_MAX_SENTENCES} 句")

    (out_dir / "classroom-p6.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if failures:
        print("P6 自测失败：")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(
        json.dumps(
            {
                "ok": True,
                "artifact_dir": str(out_dir),
                "chat_log_height_px": height,
                "controls": {
                    "no_focus": (report["controls_no_focus"] or {}).get("count"),
                    "focus": (report["controls_focus"] or {}).get("count"),
                },
                "l1_answer": answer,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
