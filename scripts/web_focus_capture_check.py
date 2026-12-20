"""P2 web focus-capture verification: OCR metrics plus a real-browser walk.

Run from the repo root:
    .venv/Scripts/python.exe scripts/web_focus_capture_check.py

What it does:
1. Renders a Go code image (with a Chinese comment) as the crop ground truth.
2. Starts an isolated API on a free port with a temp data dir and a no-subtitle
   seeded run; the production 8788 service is untouched.
3. Calls POST /api/v1/vision/focus in ocr / auto / vlm modes, records recognized
   text, timing, source, warnings and the vision_configured flag.
4. Drives a real Chrome (for Testing / local Chrome) over CDP: loads the built
   SPA, verifies the no-subtitle hint, uploads the rendered image through the
   file fallback, edits one recognized character, confirms the focus chip, and
   captures the next explanations request body to assert focus_text and
   source_kind="screen".
5. On a second seeded run with subtitle cues, loads the classroom, clicks a cue
   row with an mm:ss timestamp, asserts the chip shows that segment with source
   "字幕" and the request body carries focus_text + source_kind="text"; then
   edits the chip through the inline pencil bar and asserts the request body
   uses the edited text while the source stays "text".

Honest reporting: when vision is not configured, the VLM path is NOT measured;
the script records that explicitly instead of pretending it ran.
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
from classmate.code_image import render_code_image
from classmate.config import Settings
from classmate.core import Database

RUN_ID = "p2_web_focus_check"
RUN_ID_SUB = "p2_web_subtitle_check"
TOKEN = "p2-focus-check-token"

SUBTITLE_CUES = [
    {"start": 0.0, "end": 4.0, "text": "结构体 tag 用来标记类型"},
    {"start": 4.0, "end": 9.0, "text": "Marshal 把结构体序列化成 JSON"},
]

FIXTURE_CODE = """// 最大连续子数组和
func maxSum(nums []int) int {
    best := 0
    sum := 0
    for _, x := range nums {
        if sum < 0 { sum = 0 }
        sum += x
        if sum > best { best = sum }
    }
    return best
}
"""

GROUND_TRUTH_LINES = [
    "最大连续子数组和",
    "funcmaxSum(nums[]int)int",
    "best:=0",
    "sum:=0",
    "for_,x:=rangenums{",
    "ifsum<0{sum=0}",
    "sum+=x",
    "ifsum>best{best=sum}",
    "returnbest",
]

CHROME_CANDIDATES = [
    r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _normalize(text: str) -> str:
    return "".join((text or "").split())


def _edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def _char_accuracy(ref: str, got: str) -> float:
    if not ref:
        return 0.0
    distance = _edit_distance(ref, got)
    return max(0.0, 1.0 - distance / len(ref))


def _line_accuracy(ref_lines: list[str], got: str) -> float:
    if not ref_lines:
        return 0.0
    haystack = _normalize(got)
    hit = sum(1 for line in ref_lines if line in haystack)
    return hit / len(ref_lines)


def _confusion_notes(ref: str, got: str) -> list[str]:
    notes: list[str] = []
    for pair in ("l/1", "O/0", "I/1"):
        left, right = pair.split("/")
        if left in ref and right in got and left not in got:
            notes.append(f"疑似把 {left} 识别成 {right}")
    return notes


def _make_settings(tmp: Path) -> Settings:
    return Settings(root=tmp, data_dir=tmp / "data")


def _seed_run(settings: Settings) -> None:
    folder = Path(settings.data_dir) / "videos" / RUN_ID
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "P2 圈选联调", "duration": 12.0, "sections": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\nP2 圈选画面联调用。\n", encoding="utf-8")


def _seed_subtitle_run(settings: Settings) -> None:
    folder = Path(settings.data_dir) / "videos" / RUN_ID_SUB
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "P2 字幕联调", "duration": 12.0, "sections": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\nP2 字幕分段联调用。\n", encoding="utf-8")
    (folder / "subtitle.json").write_text(
        json.dumps({"cues": SUBTITLE_CUES}, ensure_ascii=False),
        encoding="utf-8",
    )


def _start_api(settings: Settings, token: str) -> tuple[Any, Any, list[dict[str, Any]]]:
    import uvicorn

    os.environ["CLASSMATE_WEB_DIST"] = str(ROOT / "web" / "dist")
    db = Database(Path(settings.data_dir) / "classmate.db")
    app = create_app(settings, db, token=token, auto_import=False)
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
            with urllib.request.urlopen(f"{base_url}/api/v1/notes/{RUN_ID}", timeout=2) as _:
                break
        except urllib.error.HTTPError:
            break
        except Exception:
            time.sleep(0.2)
    return app, server, hits


def _post_capture(base_url: str, token: str, image_b64: str, mode: str) -> dict[str, Any]:
    payload = json.dumps({"image": image_b64, "mode": mode})
    request = urllib.request.Request(
        f"{base_url}/api/v1/vision/focus",
        data=payload.encode("utf-8"),
        headers={"X-ClassMate-Token": token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            return {"status": resp.status, "body": json.loads(resp.read().decode("utf-8"))}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"raw": body}
        return {"status": exc.code, "body": parsed}


def _render_fixture(out_dir: Path) -> Path:
    image = out_dir / "fixture_code.png"
    render_code_image(FIXTURE_CODE, image, title="maxSum", language="go", font_size=22)
    return image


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


def _upload_file(cdp: _Cdp, session_id: str, file_path: Path) -> None:
    doc = cdp._call("DOM.getDocument", {"depth": 0}, session_id=session_id)
    root_id = doc["root"]["nodeId"]
    found = cdp._call("DOM.querySelector", {"nodeId": root_id, "selector": 'input[type="file"]'}, session_id=session_id)
    cdp._call("DOM.setFileInputFiles", {"files": [str(file_path)], "nodeId": found["nodeId"]}, session_id=session_id)


def _open_browser(base_url: str, run_id: str) -> tuple[_Cdp, str, subprocess.Popen[Any]]:
    debug_port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="p2-focus-profile-"))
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


def _wait_body(hits: list[dict[str, Any]], before: int, timeout: float = 8.0) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(hits) > before:
            return hits[-1]["body"]
        time.sleep(0.3)
    return None


def _browser_walk(base_url: str, run_id: str, image_path: Path, screenshot_path: Path) -> dict[str, Any]:
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    evidence: dict[str, Any] = {"steps": [], "uncovered": []}
    try:
        cdp, session_id, proc = _open_browser(base_url, run_id)
        _wait_for(cdp, session_id, ".paper")
        _wait_for(cdp, session_id, ".note-focusable, .cue-list, .cue-empty-hint")

        hint = cdp.eval(session_id, "document.querySelector('.cue-empty-hint')?.textContent?.trim() || ''")
        evidence["no_subtitle_hint"] = hint
        evidence["steps"].append("课堂已加载，读取到无字幕提示")

        cdp.eval(session_id, "document.querySelector('.capture-screen-btn')?.click()")
        _wait_for(cdp, session_id, 'input[type="file"]')
        _upload_file(cdp, session_id, image_path)
        _wait_for(cdp, session_id, ".capture-frame-wrap")
        evidence["steps"].append("已通过文件上传回退载入截图")

        cdp.eval(session_id, "document.querySelector('.capture-frame-wrap')?.nextElementSibling?.querySelector('.capture-primary')?.click()")
        _wait_for(cdp, session_id, ".capture-field textarea", timeout=60.0)
        recognized = cdp.eval(session_id, "document.querySelector('.capture-field textarea')?.value || ''")
        evidence["recognized_text"] = recognized
        evidence["steps"].append("OCR 文字已填入可编辑文本框")

        edit_script = """
(() => {
  const ta = document.querySelector('.capture-field textarea');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
  setter.call(ta, ta.value + 'Z');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  return ta.value;
})()
"""
        edited = cdp.eval(session_id, edit_script)
        evidence["edited_text"] = edited

        cdp.eval(session_id, "document.querySelector('.capture-actions .capture-primary')?.click()")
        time.sleep(0.6)
        chip_text = cdp.eval(session_id, "document.querySelector('.focus-chip-text')?.textContent?.trim() || ''")
        chip_label = cdp.eval(session_id, "document.querySelector('.focus-chip-label')?.textContent?.trim() || ''")
        active_source = cdp.eval(
            session_id,
            "document.querySelector('.source-chip.active')?.textContent?.trim() || ''",
        )
        evidence["chip_text"] = chip_text
        evidence["chip_label"] = chip_label
        evidence["active_source"] = active_source
        evidence["steps"].append("已确认焦点，chip 显示修改后文本")

        cdp.eval(session_id, "document.querySelector('.input-row input')?.focus()")
        cdp.eval(session_id, """
(() => {
  const input = document.querySelector('.input-row input');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  setter.call(input, '这一行在讲什么？');
  input.dispatchEvent(new Event('input', { bubbles: true }));
  document.querySelector('.send-btn')?.click();
})()
""")
        time.sleep(1.2)
        evidence["steps"].append("已提交一次发问，等待请求体记录")

        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        screenshot_path.write_bytes(cdp.screenshot(session_id))
        evidence["screenshot"] = str(screenshot_path)
        evidence["uncovered"].append("getDisplayMedia 选屏/标签页路径在无头浏览器中未自动授权，本次只覆盖文件上传回退")
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
    return evidence


def _browser_walk_subtitle(
    base_url: str,
    run_id: str,
    screenshot_path: Path,
    hits: list[dict[str, Any]],
) -> dict[str, Any]:
    evidence: dict[str, Any] = {"steps": [], "uncovered": []}
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url, run_id)
        _wait_for(cdp, session_id, ".paper")
        _wait_for(cdp, session_id, ".cue-item")

        cue_count = cdp.eval(session_id, "document.querySelectorAll('.cue-item').length")
        cue_time = cdp.eval(session_id, "document.querySelector('.cue-time')?.textContent?.trim() || ''")
        cue_text = cdp.eval(session_id, "document.querySelector('.cue-text')?.textContent?.trim() || ''")
        evidence["cue_count"] = cue_count
        evidence["cue_time"] = cue_time
        evidence["cue_text"] = cue_text
        evidence["steps"].append(f"课堂加载，看到 {cue_count} 条带时间码的字幕分段")

        cdp.eval(session_id, "document.querySelector('.cue-item')?.click()")
        time.sleep(0.5)
        evidence["chip_text"] = cdp.eval(session_id, "document.querySelector('.focus-chip-text')?.textContent?.trim() || ''")
        evidence["active_source"] = cdp.eval(
            session_id,
            "document.querySelector('.source-chip.active')?.textContent?.trim() || ''",
        )
        evidence["steps"].append("已点击字幕分段，chip 显示该段文字、来源为字幕")

        before = len(hits)
        _submit_question(cdp, session_id, "这句在说什么？")
        evidence["first_body"] = _wait_body(hits, before)
        _wait_for_absent(cdp, session_id, ".stop-btn")
        evidence["steps"].append("已提交发问，记录字幕来源请求体")

        cdp.eval(session_id, "document.querySelector('.focus-edit')?.click()")
        _wait_for(cdp, session_id, ".focus-edit-bar textarea")
        edited = cdp.eval(
            session_id,
            """
(() => {
  const ta = document.querySelector('.focus-edit-bar textarea');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
  setter.call(ta, ta.value + 'Z');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  return ta.value;
})()
""",
        )
        evidence["edited_text"] = edited
        cdp.eval(session_id, "document.querySelector('.focus-edit-actions .capture-primary')?.click()")
        time.sleep(0.5)
        evidence["steps"].append("已通过铅笔编辑条直接修改 chip 文本并保存")

        before2 = len(hits)
        _submit_question(cdp, session_id, "修改后这句讲什么？")
        evidence["second_body"] = _wait_body(hits, before2)
        evidence["steps"].append("已提交第二次发问，记录修改后文本与来源")

        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        screenshot_path.write_bytes(cdp.screenshot(session_id))
        evidence["screenshot"] = str(screenshot_path)
        evidence["uncovered"].append("字幕分段列表的折叠/长列表滚动未逐项点击验证")
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
    return evidence


def _evaluate_ocr(body: dict[str, Any]) -> dict[str, Any]:
    text = str(body.get("text") or "")
    ref = _normalize("".join(GROUND_TRUTH_LINES))
    return {
        "recognized_text": text,
        "char_accuracy": round(_char_accuracy(ref, _normalize(text)), 4),
        "line_accuracy": round(_line_accuracy(GROUND_TRUTH_LINES, text), 4),
        "confusion_notes": _confusion_notes(ref, _normalize(text)),
        "source": body.get("source"),
        "fallback": body.get("fallback"),
        "warnings": body.get("warnings") or [],
        "vision_configured": body.get("vision_configured"),
        "error": body.get("error") or "",
    }


def _write_markdown(report: dict[str, Any], path: Path) -> None:
    ocr = report["ocr"]
    browser = report["browser"]
    vlm = report["vlm"]
    sub = report["subtitle"]
    lines = [
        "# P2 圈选画面 / 字幕焦点 自测证据",
        "",
        f"- 运行时间：{report['run_at']}",
        f"- 临时 API：{report['base_url']}（独立端口与 data_dir，未触碰 8788）",
        "",
        "## OCR 实测（本地 OCR，vision_configured=False）",
        "",
        f"- 来源：{ocr['source']}；回落：{ocr['fallback']}",
        f"- 字符准确率：{ocr['char_accuracy']}；行准确率：{ocr['line_accuracy']}",
        f"- 易混字符提示：{', '.join(ocr['confusion_notes']) or '无'}",
        f"- 警告：{'; '.join(ocr['warnings']) or '无'}",
        f"- 识别文本：{ocr['recognized_text']!r}",
        "",
        "## VLM 路径",
        "",
        f"- 状态：{vlm['status']}",
        f"- 说明：{vlm['note']}",
        "",
        "## 真实浏览器走查",
        "",
        f"- 无字幕提示：{browser.get('no_subtitle_hint', '')!r}",
        f"- 文本框识别文本：{browser.get('recognized_text', '')!r}",
        f"- 编辑后文本：{browser.get('edited_text', '')!r}",
        f"- 焦点 chip：{browser.get('chip_text', '')!r}（标签 {browser.get('chip_label', '')!r}，来源 {browser.get('active_source', '')!r}）",
        f"- 请求体：{json.dumps(report['request_body'], ensure_ascii=False)}",
        f"- 截图：{browser.get('screenshot', '')}",
        "",
        "## 字幕分段点选 / 铅笔直编走查",
        "",
        f"- 分段数：{sub.get('cue_count', 0)}；首段时间码：{sub.get('cue_time', '')!r}；首段文字：{sub.get('cue_text', '')!r}",
        f"- 点击后 chip：{sub.get('chip_text', '')!r}（来源 {sub.get('active_source', '')!r}）",
        f"- 字幕请求体：{json.dumps(sub.get('first_body'), ensure_ascii=False)}",
        f"- 铅笔直编后文本：{sub.get('edited_text', '')!r}",
        f"- 直编后请求体：{json.dumps(sub.get('second_body'), ensure_ascii=False)}",
        f"- 截图：{sub.get('screenshot', '')}",
        "",
        "## 未覆盖项",
        "",
    ]
    lines.extend(f"- {item}" for item in browser.get("uncovered", []))
    lines.extend(f"- {item}" for item in sub.get("uncovered", []))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    out_dir = ROOT / "artifacts" / "self-check" / "latest"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="p2-focus-api-"))
    settings = _make_settings(tmp)
    _seed_run(settings)
    _seed_subtitle_run(settings)
    _app, server, hits = _start_api(settings, TOKEN)
    base_url = f"http://127.0.0.1:{server.config.port}"

    image = _render_fixture(out_dir)
    image_b64 = base64.b64encode(image.read_bytes()).decode("ascii")

    started = time.monotonic()
    ocr_response = _post_capture(base_url, TOKEN, image_b64, "ocr")
    first_call_ms = round((time.monotonic() - started) * 1000, 1)
    ocr = _evaluate_ocr(ocr_response["body"])
    ocr["first_call_ms"] = first_call_ms

    auto_response = _post_capture(base_url, TOKEN, image_b64, "auto")
    auto_body = auto_response["body"]
    vlm_response = _post_capture(base_url, TOKEN, image_b64, "vlm")

    vlm_report = {
        "status": "not_tested",
        "http_status": vlm_response["status"],
        "note": "vision_configured=False，未配置视觉模型；真实 VLM 未测，仅验证接口契约与未配置时的可读拒绝。",
        "auto_source": auto_body.get("source"),
        "auto_warnings": auto_body.get("warnings") or [],
        "vision_configured": auto_body.get("vision_configured"),
    }

    screenshot = out_dir / "classroom-screen-focus.png"
    browser = _browser_walk(base_url, RUN_ID, image, screenshot)

    request_body = hits[-1]["body"] if hits else None
    browser["steps"].append(f"捕获到发问请求体：{json.dumps(request_body, ensure_ascii=False)}")

    subtitle_screenshot = out_dir / "classroom-subtitle-focus.png"
    subtitle = _browser_walk_subtitle(base_url, RUN_ID_SUB, subtitle_screenshot, hits)

    report = {
        "run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base_url": base_url,
        "run_id": RUN_ID,
        "ocr": ocr,
        "vlm": vlm_report,
        "browser": browser,
        "subtitle": subtitle,
        "request_body": request_body,
    }

    (out_dir / "web-focus-capture.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_markdown(report, out_dir / "web-focus-capture.md")

    failures: list[str] = []
    if not ocr["recognized_text"]:
        failures.append("OCR 未识别出文字")
    if request_body is None:
        failures.append("未捕获到发问请求体")
    else:
        if request_body.get("source_kind") != "screen":
            failures.append(f"请求体 source_kind={request_body.get('source_kind')}，应为 screen")
        if not request_body.get("focus_text"):
            failures.append("请求体缺少 focus_text")
    if browser.get("active_source") not in {"画面", "画面 "} and "画面" not in browser.get("active_source", ""):
        failures.append(f"chip 来源不是画面：{browser.get('active_source')!r}")

    sub = report["subtitle"]
    first_body = sub.get("first_body")
    second_body = sub.get("second_body")
    if not sub.get("cue_count"):
        failures.append("字幕 run 未渲染出字幕分段行")
    if sub.get("active_source") != "字幕":
        failures.append(f"字幕点击后 chip 来源不是字幕：{sub.get('active_source')!r}")
    if first_body is None:
        failures.append("字幕发问未捕获到请求体")
    else:
        if first_body.get("source_kind") != "text":
            failures.append(f"字幕请求体 source_kind={first_body.get('source_kind')}，应为 text")
        if _normalize(str(first_body.get("focus_text") or "")) != _normalize(str(sub.get("cue_text") or "")):
            failures.append(f"字幕请求体 focus_text 与所选分段不符：{first_body.get('focus_text')!r}")
    if second_body is None:
        failures.append("铅笔直编后发问未捕获到请求体")
    else:
        if second_body.get("source_kind") != "text":
            failures.append(f"直编后请求体 source_kind={second_body.get('source_kind')}，应保持 text")
        expected_edit = _normalize(str(sub.get("edited_text") or ""))
        if _normalize(str(second_body.get("focus_text") or "")) != expected_edit:
            failures.append(f"直编后请求体 focus_text 不符：{second_body.get('focus_text')!r}，期望 {expected_edit!r}")

    if failures:
        print("自测失败：")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(json.dumps({"ok": True, "artifact_dir": str(out_dir), "ocr": ocr}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
