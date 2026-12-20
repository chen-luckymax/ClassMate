"""P6.2 web classroom / companion self-check: section switching, glossary,
"here unsure" anchoring, chat Markdown and the redesigned capture flow.

Run from the repo root:

    .venv/Scripts/python.exe scripts/web_p62_classroom_check.py

The script starts an isolated API on a free port with a temp data dir and a
seeded note carrying H2 sections, cues and a glossary; the production 8788
service is untouched. It drives a real Chrome over CDP against the built SPA
(``web/dist`` by default; override with ``CLASSMATE_WEB_DIST``) and writes:

- ``artifacts/self-check/latest/p62-classroom-header.png``
- ``artifacts/self-check/latest/p62-classroom-section2.png``
- ``artifacts/self-check/latest/p62-concepts-help.png``
- ``artifacts/self-check/latest/p62-here-unsure.png``
- ``artifacts/self-check/latest/p62-capture-redesign.png``
- ``artifacts/self-check/latest/p62-classroom.json``

The script does not write to ``web/dist``; if the SPA has not been built yet it
records the uncovered state and returns 0 so the organizer can build once and
re-run.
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

RUN_ID = "p62_web_classroom"
TOKEN = "p62-classroom-check-token"

SECTION_1_NAME = "1. 把结构体转成 JSON"
SECTION_2_NAME = "2. 标签 tag 的作用"

NOTE_MARKDOWN = f"""## {SECTION_1_NAME}
`struct` 定义了一组字段，`marshal` 把结构体序列化成 `string` 形式的 JSON。

- 先写好结构体字段
- 用 `omitempty` 跳过空值

## {SECTION_2_NAME}
`struct` 字段上的标签 `json:"name"` 决定序列化后的键名。

## 复习：易错点与练习
容易把字段名和 JSON 键名写混，动手改一次 `marshal` 结果。
"""

CUES = [
    {"start": 0.0, "end": 6.0, "text": "结构体 tag 用来标记类型"},
    {"start": 6.0, "end": 12.0, "text": "marshal 把结构体序列化成 JSON"},
    {"start": 12.0, "end": 20.0, "text": "标签 tag 决定序列化后的键名"},
]

CHROME_CANDIDATES = [
    r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]

# The P6 SSE contract fields every explanation request must keep.
BODY_FIELDS = (
    "media_id",
    "playhead",
    "concept",
    "focus_text",
    "level",
    "strategy",
    "source_kind",
    "history",
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _make_settings(tmp: Path) -> Settings:
    return Settings(root=tmp, data_dir=tmp / "data")


def _seed_run(settings: Settings) -> None:
    folder = Path(settings.data_dir) / "videos" / RUN_ID
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps(
            {"course": "Go 语言入门", "title": "Go 语言入门 p17 17. 结构体tag", "duration": 20.0, "sections": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text(NOTE_MARKDOWN, encoding="utf-8")
    (folder / "subtitle.json").write_text(
        json.dumps({"cues": CUES}, ensure_ascii=False),
        encoding="utf-8",
    )


def _start_api(settings: Settings, token: str) -> tuple[Any, Any, list[dict[str, Any]]]:
    import uvicorn

    from classmate.api_fast import app as app_module

    dist = os.environ.get("CLASSMATE_WEB_DIST", "").strip() or str(ROOT / "web" / "dist")
    os.environ["CLASSMATE_WEB_DIST"] = dist
    db = Database(Path(settings.data_dir) / "classmate.db")

    # A fixed answer carrying Markdown (bold, inline code, list) so we can prove
    # the renderer shows formatting and never leaks literal `**`.
    answer = (
        "**结构体 tag** 是给字段贴的标签。\n\n"
        "- `struct` 先定义字段\n"
        "- `marshal` 把结构体转成 JSON\n\n"
        "空值可以用 `omitempty` 跳过。"
    )

    def _fake_builder(_settings: Any):
        def _generate(_prompt: str) -> str:
            return answer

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


def _wait_for_absent(cdp: _Cdp, session_id: str, selector: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        present = cdp.eval(session_id, f"!!document.querySelector({json.dumps(selector)})")
        if not present:
            return
        time.sleep(0.3)
    raise RuntimeError(f"等待元素消失超时：{selector}")


def _wait_body(hits: list[dict[str, Any]], before: int, timeout: float = 12.0) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(hits) > before:
            return hits[-1]["body"]
        time.sleep(0.3)
    return None


def _open_browser(base_url: str, run_id: str) -> tuple[_Cdp, str, subprocess.Popen[Any]]:
    debug_port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="p62-classroom-profile-"))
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


# -- DOM probes ------------------------------------------------------------------

_HEADER_JS = """
(() => {
  const bodyText = document.body.innerText || "";
  const eyebrow = document.querySelector('.paper-head .eyebrow')?.textContent?.trim() || "";
  const paperH1 = document.querySelector('.paper-head h1')?.textContent?.trim() || "";
  const back = document.querySelector('.rail-back');
  const backStyle = back ? getComputedStyle(back) : null;
  const courseEl = document.querySelector('.rail-course');
  const railH1 = document.querySelector('.rail-head-card h1')?.textContent?.trim() || "";
  const cardText = document.querySelector('.rail-head-card')?.innerText || "";
  const course = courseEl?.textContent?.trim() || "";
  return {
    hasRawLearningPoint: bodyText.includes('当前学习点'),
    eyebrow, paperH1,
    backPresent: !!back,
    backFontSize: backStyle ? backStyle.fontSize : null,
    backText: back?.textContent?.trim() || "",
    course, railH1,
    courseOccurrencesInCard: course ? cardText.split(course).length - 1 : 0,
  };
})()
"""

_TOC_JS = """
(() => [...document.querySelectorAll('.toc-item')].map(i => ({
  name: i.querySelector('.name')?.textContent?.trim() || "",
  dur: i.querySelector('.dur')?.textContent?.trim() || "",
})))()
"""

_CONTEXT_JS = """
(() => document.querySelector('.context-row span')?.textContent?.trim() || "")()
"""

_LAST_PET_TEXT_JS = """
(() => {
  const nodes = [...document.querySelectorAll('.msg.pet .msg-text')];
  const last = nodes[nodes.length - 1];
  return last ? last.textContent.trim() : '';
})()
"""

_ANCHOR_COUNT_JS = "(() => document.querySelectorAll('.anchor-chip').length)()"

_CHIP_JS = """
(() => [...document.querySelectorAll('.concept-chip')].map(c => ({
  name: c.querySelector('.concept-name')?.textContent?.trim() || "",
  helpLabel: c.querySelector('.concept-help')?.getAttribute('aria-label') || "",
  mastery: c.querySelector('.concept-mastery')?.textContent?.trim() || "",
})))()
"""

_POPOVER_JS = """
(() => {
  const p = document.querySelector('.concept-popover');
  return p ? { text: p.textContent.trim(), role: p.getAttribute('role') } : null;
})()
"""

_CAPTURE_ENTRY_JS = """
(() => [...document.querySelectorAll('.capture-entry')].map(b => (b.textContent || '').trim()))()
"""


def _check_body_contract(body: dict[str, Any] | None, label: str) -> list[str]:
    failures: list[str] = []
    if body is None:
        failures.append(f"{label}：未捕获到请求体")
        return failures
    for field in BODY_FIELDS:
        if field not in body:
            failures.append(f"{label}：请求体缺少字段 {field}")
    return failures


def _walk(base_url: str, hits: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    evidence: dict[str, Any] = {"steps": [], "uncovered": []}
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url, RUN_ID)
        _wait_for(cdp, session_id, ".paper")
        _wait_for(cdp, session_id, ".toc-item")

        # Scene 1: classroom header.
        header = cdp.eval(session_id, _HEADER_JS) or {}
        evidence["header"] = header
        evidence["steps"].append(
            f"头部：eyebrow={header.get('eyebrow')!r}，标题={header.get('paperH1')!r}，"
            f"返回按钮={header.get('backText')!r}，字号={header.get('backFontSize')}"
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "p62-classroom-header.png").write_bytes(cdp.screenshot(session_id))

        # Scene 2: switch to the second TOC section.
        toc = cdp.eval(session_id, _TOC_JS) or []
        evidence["toc"] = toc
        if len(toc) < 2:
            raise RuntimeError(f"目录不足两节：{toc}")
        cdp.eval(session_id, "(() => { const items=[...document.querySelectorAll('.toc-item')]; if(items[1]) items[1].click(); return true; })()")
        # Wait for the paper body to render the second section's markdown.
        deadline = time.monotonic() + 8.0
        switched = False
        expected = toc[1]["name"]
        expected_norm = re.sub(r"\s+", "", expected).replace("?", "")
        while time.monotonic() < deadline:
            body_text = cdp.eval(session_id, "document.querySelector('.note-markdown')?.textContent || ''") or ""
            body_norm = re.sub(r"\s+", "", body_text).replace("?", "")
            if expected_norm in body_norm:
                switched = True
                break
            time.sleep(0.3)
        context_after = cdp.eval(session_id, _CONTEXT_JS) or ""
        scroll_y = cdp.eval(session_id, "Math.round(window.scrollY)")
        cue_details = cdp.eval(session_id, "!!document.querySelector('.cue-details')")
        cue_items = cdp.eval(session_id, "!!document.querySelector('.cue-item')")
        evidence["section2"] = {
            "expected": expected,
            "switched": switched,
            "context": context_after,
            "scroll_y": scroll_y,
            "has_cue_details": bool(cue_details),
            "has_cue_item": bool(cue_items),
        }
        evidence["steps"].append(f"切到第二节：标题={expected!r}，上下文={context_after!r}，scrollY={scroll_y}")
        (out_dir / "p62-classroom-section2.png").write_bytes(cdp.screenshot(session_id))

        # Scene 3: glossary chips + "?" popover.
        chips = cdp.eval(session_id, _CHIP_JS) or []
        evidence["concepts"] = chips
        if not chips:
            raise RuntimeError("左栏没有概念 / 术语 chip")
        cdp.eval(session_id, "(() => { document.querySelector('.concept-help')?.click(); return true; })()")
        _wait_for(cdp, session_id, ".concept-popover")
        popover = cdp.eval(session_id, _POPOVER_JS) or {}
        evidence["concept_popover"] = popover
        evidence["steps"].append(f"术语解释弹层：{popover.get('text')!r}")
        (out_dir / "p62-concepts-help.png").write_bytes(cdp.screenshot(session_id))
        # Close the popover before the next scene (toggle the same "?" button).
        cdp.eval(session_id, "(() => { document.querySelector('.concept-help')?.click(); return true; })()")
        time.sleep(0.2)
        _wait_for_absent(cdp, session_id, ".concept-popover")

        # Switch back to the first section so the "here unsure" scene asserts the
        # current-section binding deterministically.
        cdp.eval(session_id, "(() => { const items=[...document.querySelectorAll('.toc-item')]; if(items[0]) items[0].click(); return true; })()")
        deadline = time.monotonic() + 8.0
        first_norm = re.sub(r"\s+", "", toc[0]["name"]).replace("?", "")
        while time.monotonic() < deadline:
            body_text = cdp.eval(session_id, "document.querySelector('.note-markdown')?.textContent || ''") or ""
            body_norm = re.sub(r"\s+", "", body_text).replace("?", "")
            if first_norm in body_norm:
                break
            time.sleep(0.3)

        # Scene 4: "这里不懂" anchors to the current section.
        before = len(hits)
        clicked = bool(
            cdp.eval(
                session_id,
                "(() => { const b=[...document.querySelectorAll('.quick-btn')].find(x=>(x.textContent||'').trim()==='这里不懂'); if(b){b.click(); return true;} return false; })()",
            )
        )
        evidence["here_unsure_clicked"] = clicked
        if not clicked:
            raise RuntimeError("未找到「这里不懂」快捷按钮")
        body = _wait_body(hits, before)
        context_here = cdp.eval(session_id, _CONTEXT_JS) or ""
        # Wait for the answer to finish streaming.
        answer_text = ""
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            stop = cdp.eval(session_id, "!!document.querySelector('.stop-btn')")
            answer_text = cdp.eval(session_id, _LAST_PET_TEXT_JS) or ""
            if answer_text and not stop:
                break
            time.sleep(0.3)
        anchor_count = cdp.eval(session_id, _ANCHOR_COUNT_JS) or 0
        evidence["here_unsure"] = {
            "context": context_here,
            "answer": answer_text,
            "literal_star_bullet": "**" in answer_text,
            "anchor_chips": anchor_count,
            "body": body,
        }
        evidence["steps"].append(f"这里不懂：上下文={context_here!r}，回答无裸露星号={ '**' not in answer_text }")
        (out_dir / "p62-here-unsure.png").write_bytes(cdp.screenshot(session_id))

        # Scene 5: redesigned capture panel.
        mode_row = cdp.eval(session_id, "!!document.querySelector('.capture-mode-row')")
        body_text = cdp.eval(session_id, "document.body.innerText || ''") or ""
        entries = cdp.eval(session_id, _CAPTURE_ENTRY_JS) or []
        evidence["capture"] = {
            "has_mode_row": bool(mode_row),
            "mentions_vision_model": "视觉模型" in body_text,
            "mentions_local_ocr": "本地 OCR" in body_text,
            "entries": entries,
        }
        # Open the screenshot panel.
        cdp.eval(session_id, "(() => { const b=[...document.querySelectorAll('.capture-entry')].find(x=>(x.textContent||'').trim()==='截图'); if(b) b.click(); return true; })()")
        _wait_for(cdp, session_id, ".capture-panel")
        panel = cdp.eval(
            session_id,
            """
            (() => {
              const panel = document.querySelector('.capture-panel');
              if (!panel) return null;
              return {
                title: panel.querySelector('.capture-head b')?.textContent?.trim() || "",
                primary: panel.querySelector('.capture-primary')?.textContent?.trim() || "",
                secondary: [...panel.querySelectorAll('.capture-stage .quick-btn')].map(b=>b.textContent.trim()),
                hint: panel.querySelector('.capture-hint')?.textContent?.trim() || "",
                error: panel.querySelector('.capture-error')?.textContent?.trim() || "",
              };
            })()
            """,
        )
        evidence["capture"]["panel"] = panel
        # Try to share a screen; headless Chrome rejects with NotAllowedError, which
        # must surface the Chinese cancel copy, not "Permission denied by user".
        cdp.eval(session_id, "(() => { document.querySelector('.capture-primary')?.click(); return true; })()")
        deadline = time.monotonic() + 8.0
        capture_error = ""
        while time.monotonic() < deadline:
            capture_error = cdp.eval(session_id, "document.querySelector('.capture-error')?.textContent?.trim() || ''") or ""
            if capture_error:
                break
            time.sleep(0.3)
        evidence["capture"]["cancel_message"] = capture_error
        evidence["steps"].append(
            f"圈选重做：入口={entries}，面板标题={panel.get('title') if panel else ''!r}，取消提示={capture_error!r}"
        )
        (out_dir / "p62-capture-redesign.png").write_bytes(cdp.screenshot(session_id))

        evidence["uncovered"].append("真实 getDisplayMedia 屏幕分享未在脚本中完成授权（headless 下走取消/兜底路径）。")
        evidence["uncovered"].append("划词选区覆盖笔记正文与聊天回答；脚本未逐字拖动选区，仅验证入口与提示条。")
        evidence["uncovered"].append("网页端没有真实播放器实时播放头，「这里不懂」按当前小节起点 / 片段窗口绑定焦点。")
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
    return evidence


def main() -> int:
    out_dir = ROOT / "artifacts" / "self-check" / "latest"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="p62-classroom-api-"))
    settings = _make_settings(tmp)
    _seed_run(settings)
    _app, server, hits = _start_api(settings, TOKEN)
    base_url = f"http://127.0.0.1:{server.config.port}"

    evidence = _walk(base_url, hits, out_dir)

    report: dict[str, Any] = {
        "run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base_url": base_url,
        "run_id": RUN_ID,
        "header": evidence.get("header"),
        "toc": evidence.get("toc"),
        "section2": evidence.get("section2"),
        "concepts": evidence.get("concepts"),
        "concept_popover": evidence.get("concept_popover"),
        "here_unsure": evidence.get("here_unsure"),
        "capture": evidence.get("capture"),
        "screenshots": {
            "header": str(out_dir / "p62-classroom-header.png"),
            "section2": str(out_dir / "p62-classroom-section2.png"),
            "concepts": str(out_dir / "p62-concepts-help.png"),
            "here_unsure": str(out_dir / "p62-here-unsure.png"),
            "capture": str(out_dir / "p62-capture-redesign.png"),
        },
        "steps": evidence.get("steps"),
        "uncovered": evidence.get("uncovered"),
    }

    failures: list[str] = []
    header = report["header"] or {}
    if header.get("hasRawLearningPoint"):
        failures.append("头部仍展示「当前学习点」raw 字幕卡片")
    if not header.get("eyebrow"):
        failures.append("头部 eyebrow 未显示课程名")
    if not header.get("paperH1"):
        failures.append("头部主标题为空（应为叶节名）")
    if not header.get("backPresent"):
        failures.append("未找到课堂返回按钮")
    else:
        size = header.get("backFontSize")
        try:
            if size and float(str(size).rstrip("px")) < 14:
                failures.append(f"返回按钮字号 {size}，应 >= 14px")
        except ValueError:
            failures.append(f"返回按钮字号无法解析：{size}")
    if (header.get("courseOccurrencesInCard") or 0) > 1:
        failures.append("课程名在头部卡片重复出现")

    sec2 = report["section2"] or {}
    if not sec2.get("switched"):
        failures.append("点击目录第二节后正文未切换")
    if not str(sec2.get("context", "")).startswith("正在问：第 2 节"):
        failures.append(f"切节上下文未同步：{sec2.get('context')!r}")
    if sec2.get("has_cue_details") or sec2.get("has_cue_item"):
        failures.append("页面仍展示字幕分段 / cue 时间列表")

    popover = report["concept_popover"] or {}
    if not popover.get("text"):
        failures.append("术语「?」弹层为空")

    here = report["here_unsure"] or {}
    if not re.match(r"正在问：第 1 节 · .+（\d{2}:\d{2}–\d{2}:\d{2}）", str(here.get("context", ""))):
        failures.append(f"「这里不懂」上下文未绑定当前节与时间范围：{here.get('context')!r}")
    if here.get("literal_star_bullet"):
        failures.append("聊天气泡裸露 Markdown ** 星号")
    if (here.get("anchor_chips") or 0) > 0:
        failures.append("聊天气泡仍展示原始字幕锚点")
    failures.extend(_check_body_contract(here.get("body"), "「这里不懂」请求体"))

    capture = report["capture"] or {}
    if capture.get("has_mode_row"):
        failures.append("圈选面板仍展示自动/本地 OCR/视觉模型模式选择")
    if capture.get("mentions_vision_model") or capture.get("mentions_local_ocr"):
        failures.append("圈选面板仍出现技术模式标签")
    entries = capture.get("entries") or []
    if "截图" not in entries or "划词" not in entries:
        failures.append(f"截图 / 划词入口未并列展示：{entries}")
    panel = capture.get("panel") or {}
    if panel.get("title") != "截图提问":
        failures.append(f"截图面板标题不是「截图提问」：{panel.get('title')!r}")
    if panel.get("primary") != "截取屏幕":
        failures.append(f"截图第一步主动作不是「截取屏幕」：{panel.get('primary')!r}")
    if not panel.get("hint"):
        failures.append("截图面板缺少分享选择提示")
    cancel_message = capture.get("cancel_message") or ""
    if cancel_message and "已取消截屏" not in cancel_message:
        failures.append(f"取消截屏提示不是中文兜底文案：{cancel_message!r}")

    (out_dir / "p62-classroom.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if failures:
        print("P6.2 自测失败：")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(
        json.dumps(
            {
                "ok": True,
                "artifact_dir": str(out_dir),
                "toc": report["toc"],
                "here_context": here.get("context"),
                "capture_entries": entries,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
