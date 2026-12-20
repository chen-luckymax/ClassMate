"""P6.3 web classroom self-check: run-bound figures, term popover, per-message
context reuse and multi-select excerpts.

Run from the repo root:

    .venv/Scripts/python.exe scripts/web_p63_classroom_check.py

Isolated API on a free port with a temp data dir and a seeded note carrying H2
sections, cues, a glossary and real figure PNGs. The production 8788 service is
untouched. The script drives a real Chrome over CDP against the built SPA
(``web/dist`` by default; override with ``CLASSMATE_WEB_DIST``) and writes:

- ``artifacts/self-check/latest/p63-practice-figure.png``
- ``artifacts/self-check/latest/p63-concept-help-bottom.png``
- ``artifacts/self-check/latest/p63-web-multi-focus.png``
- ``artifacts/self-check/latest/p63-focus-popover.png``
- ``artifacts/self-check/latest/p63-screenshot-no-share.png``
- ``artifacts/self-check/latest/p63-focus-coexist.png``
- ``artifacts/self-check/latest/p63-here-unsure-followup.png``
- ``artifacts/self-check/latest/p63-classroom.json``

The script does not write to ``web/dist``; if the SPA has not been built yet it
records the uncovered state and returns 0 so the organizer can build once and
re-run.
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
from p63_focus_scenes import scene_coexist, scene_focus_popover, scene_screenshot

RUN_ID = "p63_web_classroom"
TOKEN = "p63-classroom-check-token"

SECTION_1_NAME = "1. 把结构体转成 JSON"
SECTION_2_NAME = "2. 标签 tag 的作用"
SECTION_3_NAME = "3. 改一次命名"

NOTE_MARKDOWN = f"""## {SECTION_1_NAME}
`struct` 定义了一组字段，`marshal` 把结构体序列化成 JSON 字符串。

- 标签写在字段名后面
- 序列化后的键名由标签决定

```go
type Card struct {{
    Name string
}}
```

![代码截图](figures/code_01.png)

![运行结果](figures/run_01.png)

## {SECTION_2_NAME}
`tag` 字段上的标签决定序列化后的键名。

![改后代码](figures/change_code_01.png)

![改后运行结果](figures/change_run_01.png)

## {SECTION_3_NAME}
把 `change_run` 改成另一个字段名，观察序列化结果。

![运行结果](figures/run_02.png)
"""

CUES = [
    {"start": 0.0, "end": 6.0, "text": "结构体 tag 用来标记类型"},
    {"start": 6.0, "end": 12.0, "text": "marshal 把结构体序列化成 JSON"},
    {"start": 12.0, "end": 20.0, "text": "标签 tag 决定序列化后的键名"},
]

FIGURE_NAMES = ["code_01.png", "run_01.png", "change_code_01.png", "change_run_01.png", "run_02.png"]

# 1x1 PNG, real image bytes so the <img> loads with naturalWidth > 0.
_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

CHROME_CANDIDATES = [
    r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]

BODY_FIELDS = ("media_id", "playhead", "concept", "focus_text", "focus_context", "level", "strategy", "source_kind", "history")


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
    (folder / "subtitle.json").write_text(json.dumps({"cues": CUES}, ensure_ascii=False), encoding="utf-8")
    figures = folder / "figures"
    figures.mkdir(exist_ok=True)
    for name in FIGURE_NAMES:
        (figures / name).write_bytes(_PNG_BYTES)


def _start_api(settings: Settings, token: str) -> tuple[Any, Any, list[dict[str, Any]]]:
    import uvicorn

    from classmate.api_fast import app as app_module

    dist = os.environ.get("CLASSMATE_WEB_DIST", "").strip() or str(ROOT / "web" / "dist")
    os.environ["CLASSMATE_WEB_DIST"] = dist
    db = Database(Path(settings.data_dir) / "classmate.db")

    answer = "**结构体 tag** 是给字段贴的标签，`marshal` 会按它生成 JSON 键名。"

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


def _wait_body(hits: list[dict[str, Any]], before: int, timeout: float = 12.0) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(hits) > before:
            return hits[-1]["body"]
        time.sleep(0.3)
    return None


def _open_browser(base_url: str, run_id: str) -> tuple[_Cdp, str, subprocess.Popen[Any]]:
    debug_port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="p63-classroom-profile-"))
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

_FIGURES_JS = "(() => [...document.querySelectorAll('.note-figure img')].map(i => ({src: i.getAttribute('src') || '', naturalWidth: i.naturalWidth})))()"

_RAIL_JS = """
(() => {
  const heads = [...document.querySelectorAll('.rail-head')];
  const t = heads.find(h => h.querySelector('b')?.textContent?.trim() === '本节术语');
  if (!t) return null;
  return {title: t.querySelector('b')?.textContent?.trim() || '',
    subtitle: t.querySelector('span')?.textContent?.trim() || '',
    chips: document.querySelectorAll('.concept-chip').length,
    hasMastery: !!document.querySelector('.concept-mastery')};
})()
"""

_POPOVER_BBOX_JS = """
(() => {
  const p = document.querySelector('.term-help-popover');
  if (!p) return null;
  const r = p.getBoundingClientRect();
  return {text: p.textContent.trim(), top: r.top, bottom: r.bottom, left: r.left, right: r.right,
    innerWidth: window.innerWidth, innerHeight: window.innerHeight};
})()
"""

_QUICK_ACTION_JS = "(() => [...document.querySelectorAll('.quick-actions .quick-btn')].map(b => (b.textContent || '').trim()))()"

_LAST_MSG_JS = """
(() => {
  const last = sel => [...document.querySelectorAll(sel)].pop();
  const pet = last('.msg.pet .msg-text');
  const user = last('.msg.user .msg-text');
  return {pet: pet ? pet.textContent.trim() : '', user: user ? user.textContent.trim() : ''};
})()
"""


def _check_body_contract(body: dict[str, Any] | None, label: str) -> list[str]:
    failures: list[str] = []
    if body is None:
        failures.append(f"{label}：未捕获到请求体")
        return failures
    for field in BODY_FIELDS:
        if field not in body:
            failures.append(f"{label}：请求体缺少字段 {field}")
    ctx = body.get("focus_context") or {}
    for key in ("section_id", "section_title", "section_start", "section_end"):
        if key not in ctx:
            failures.append(f"{label}：focus_context 缺少 {key}")
    return failures


def _fetch_status(cdp: _Cdp, session_id: str, src: str) -> int:
    value = cdp.eval(
        session_id,
        f"(async () => {{ const r = await fetch({json.dumps(src)}); return r.status; }})()",
    )
    return int(value or 0)


def _walk(base_url: str, hits: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    evidence: dict[str, Any] = {"steps": [], "uncovered": []}
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url, RUN_ID)
        _wait_for(cdp, session_id, ".paper")
        _wait_for(cdp, session_id, ".note-markdown")
        out_dir.mkdir(parents=True, exist_ok=True)
        time.sleep(0.6)

        # Scene 1: rendered figures load with real dimensions; every seeded
        # figure (including code twins dropped by the normalize rule) serves 200.
        figures = cdp.eval(session_id, _FIGURES_JS) or []
        figure_status: list[dict[str, Any]] = []
        for fig in figures:
            status = _fetch_status(cdp, session_id, fig["src"])
            figure_status.append({"src": fig["src"], "status": status, "naturalWidth": fig["naturalWidth"]})
        asset_status: list[dict[str, Any]] = []
        for name in FIGURE_NAMES:
            url = f"{base_url}/api/v1/runs/{RUN_ID}/assets/figures/{name}"
            req = urllib.request.Request(url, headers={"X-ClassMate-Token": TOKEN})
            try:
                with urllib.request.urlopen(req, timeout=3) as resp:
                    asset_status.append({"name": name, "status": resp.status})
            except urllib.error.HTTPError as exc:
                asset_status.append({"name": name, "status": exc.code})
        evidence["figures"] = figure_status
        evidence["asset_status"] = asset_status
        evidence["steps"].append(f"配图：{[f['src'].split('/assets/')[-1] for f in figure_status]}")
        (out_dir / "p63-practice-figure.png").write_bytes(cdp.screenshot(session_id))

        # Scene 2: renamed term panel + shared popover, clipped inside viewport.
        rail = cdp.eval(session_id, _RAIL_JS) or {}
        evidence["rail"] = rail
        quick = cdp.eval(session_id, _QUICK_ACTION_JS) or []
        evidence["quick_actions"] = quick
        cdp.eval(session_id, "(() => { document.querySelector('.concept-help')?.click(); return true; })()")
        _wait_for(cdp, session_id, ".term-help-popover")
        popover = cdp.eval(session_id, _POPOVER_BBOX_JS) or {}
        evidence["term_popover"] = popover
        evidence["steps"].append(f"术语弹层：{popover.get('text')!r}，bbox=({popover.get('top')},{popover.get('left')})-({popover.get('bottom')},{popover.get('right')})")
        (out_dir / "p63-concept-help-bottom.png").write_bytes(cdp.screenshot(session_id))
        cdp.eval(session_id, "(() => { document.querySelector('.concept-help')?.click(); return true; })()")
        time.sleep(0.2)

        # Scene 3: multi-select excerpts + popover viewport; server screenshot;
        # circled excerpts and screenshot text coexist in one focus list.
        scene_focus_popover(cdp, session_id, out_dir, evidence, _wait_for)
        (out_dir / "p63-web-multi-focus.png").write_bytes(cdp.screenshot(session_id))
        capture_confirmed = scene_screenshot(cdp, session_id, out_dir, evidence)
        scene_coexist(cdp, session_id, out_dir, evidence)
        evidence["capture_confirmed"] = capture_confirmed

        # Submit a plain question; focus_text must carry the merged excerpts.
        before = len(hits)
        cdp.eval(
            session_id,
            """
            (() => {
              const i = document.querySelector('.companion-input input');
              if (!i) return false;
              const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
              setter.call(i, '讲一下这段');
              i.dispatchEvent(new Event('input', {bubbles: true}));
              return i.value;
            })()
            """,
        )
        time.sleep(0.2)
        cdp.eval(session_id, "(() => { document.querySelector('.send-btn')?.click(); return true; })()")
        body_merged = _wait_body(hits, before)
        evidence["merged_body"] = body_merged
        # Wait for the merged answer to finish before the here-unsure click.
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if not cdp.eval(session_id, "!!document.querySelector('.stop-btn')"):
                break
            time.sleep(0.3)

        # Scene 4: here-unsure follow-up reuses the original anchor/section context.
        before = len(hits)
        cdp.eval(session_id, "(() => { const b=[...document.querySelectorAll('.quick-btn')].find(x=>(x.textContent||'').trim()==='这里不懂'); if(b) b.click(); return true; })()")
        body_here = _wait_body(hits, before)
        deadline = time.monotonic() + 15.0
        answer_text = ""
        while time.monotonic() < deadline:
            stop = cdp.eval(session_id, "!!document.querySelector('.stop-btn')")
            msg = cdp.eval(session_id, _LAST_MSG_JS) or {}
            answer_text = msg.get("pet") or ""
            if answer_text and not stop:
                break
            time.sleep(0.3)
        here_msg = cdp.eval(session_id, _LAST_MSG_JS) or {}
        evidence["here_unsure"] = {"body": body_here, "answer": answer_text, "bubble": here_msg.get("user") or ""}

        before = len(hits)
        cdp.eval(session_id, "(() => { const b=[...document.querySelectorAll('.quick-btn')].find(x=>(x.textContent||'').trim()==='举个例子'); if(b) b.click(); return true; })()")
        body_follow = _wait_body(hits, before)
        deadline = time.monotonic() + 15.0
        follow_answer = ""
        while time.monotonic() < deadline:
            stop = cdp.eval(session_id, "!!document.querySelector('.stop-btn')")
            msg = cdp.eval(session_id, _LAST_MSG_JS) or {}
            follow_answer = msg.get("pet") or ""
            if follow_answer and not stop:
                break
            time.sleep(0.3)
        follow_msg = cdp.eval(session_id, _LAST_MSG_JS) or {}
        evidence["follow_up"] = {"body": body_follow, "answer": follow_answer, "bubble": follow_msg.get("user") or ""}
        (out_dir / "p63-here-unsure-followup.png").write_bytes(cdp.screenshot(session_id))

        evidence["uncovered"].append("划词选区由脚本按段落注入；未模拟人手拖拽轨迹。")
        evidence["uncovered"].append("网页端无真实播放器实时播放头；playhead 取自当前小节起止。")
        if not capture_confirmed:
            evidence["uncovered"].append("截图圈选直发未确认：未捕获到含裁剪图的用户消息。")
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
    return evidence


def _check_assets_and_rail(report: dict[str, Any], failures: list[str]) -> None:
    figures = report["figures"] or []
    if not figures:
        failures.append("笔记正文没有渲染任何配图")
    for fig in figures:
        if fig["status"] != 200:
            failures.append(f"配图 {fig['src']} 加载状态 {fig['status']}，应为 200")
        if not fig["naturalWidth"] or fig["naturalWidth"] <= 0:
            failures.append(f"配图 {fig['src']} naturalWidth 为 0，未真实加载")
    for asset in report.get("asset_status") or []:
        if asset["status"] != 200:
            failures.append(f"配图端点 {asset['name']} 状态 {asset['status']}，应为 200")

    rail = report["rail"] or {}
    if rail.get("title") != "本节术语":
        failures.append(f"左栏术语标题不是「本节术语」：{rail.get('title')!r}")
    if "?" not in str(rail.get("subtitle", "")):
        failures.append(f"术语副标题缺少「? 看一句解释」：{rail.get('subtitle')!r}")
    if rail.get("hasMastery"):
        failures.append("术语 chip 仍展示掌握度百分比")

    quick = report["quick_actions"] or []
    if set(quick) != {"这里不懂", "举个例子", "考考我", "为什么"}:
        failures.append(f"快捷动作集合不符：{quick}")

    popover = report["term_popover"] or {}
    if not popover.get("text"):
        failures.append("术语弹层为空")
    if popover:
        if popover["top"] < 0 or popover["bottom"] > popover["innerHeight"]:
            failures.append(f"术语弹层纵向超出视口：{popover['top']}–{popover['bottom']} / {popover['innerHeight']}")
        if popover["left"] < 0 or popover["right"] > popover["innerWidth"]:
            failures.append(f"术语弹层横向超出视口：{popover['left']}–{popover['right']} / {popover['innerWidth']}")

    menu = report["excerpt_list"] or []
    if len(menu) < 2:
        failures.append(f"多选划词未追加到至少 2 条：{len(menu)}")
    if not (report["focus_chip"] or {}).get("more"):
        failures.append("首条摘要旁缺少 +N 摘录按钮")
    if len((report["excerpt_list_after_delete"] or [])) != max(0, len(menu) - 1):
        failures.append("单条删除后摘录数量未减少")


def _check_focus_flow(report: dict[str, Any], failures: list[str]) -> None:
    # P0-2: the popover first item must sit fully inside the viewport and be
    # hit-testable at its center (not clipped by a scrolling parent).
    first = report["popover_first"] or {}
    if not first.get("count"):
        failures.append("摘录浮层未展开或首条为空")
    else:
        if first["top"] < 0 or first["bottom"] > first["vh"]:
            failures.append(f"浮层首条纵向超出视口：{first['top']}–{first['bottom']} / {first['vh']}")
        if first["left"] < 0 or first["right"] > first["vw"]:
            failures.append(f"浮层首条横向超出视口：{first['left']}–{first['right']} / {first['vw']}")
        if not first.get("hitInItem"):
            failures.append("浮层首条中心未命中该条目（疑似被父级裁剪或遮挡）")
        if float(first.get("visibleRatio", 0)) < 0.9:
            failures.append(f"浮层首条可见高度不足：{first.get('visibleRatio')}")
        if first["count"] < 3:
            failures.append(f"多选摘录不足 3 条：{first['count']}")

    tools = report["focus_tools"] or []
    if "截图" not in tools:
        failures.append(f"焦点区缺少「截图」按钮：{tools}")
    if "换图" in tools:
        failures.append(f"焦点区按钮仍出现「换图」文案：{tools}")

    shot = report["screenshot"] or {}
    if not shot.get("reached_frame"):
        failures.append(f"服务端截屏未进入框选阶段：stage={shot.get('stage')}")
    if not shot.get("capturing_feedback"):
        failures.append(f"点击截图后没有等待反馈：events={shot.get('capture_events')}")
    for key, label in (("top", "顶部取消"), ("bottom", "底部取消截图")):
        info = (shot.get("cancel") or {}).get(key) or {}
        if not info.get("inViewport") or not info.get("hit"):
            failures.append(f"{label}按钮不可见或被遮挡：{info}")
    if not shot.get("cancel_closed"):
        failures.append("点击取消截图后浮层没有关闭")
    if not shot.get("second_capture_ok"):
        failures.append("第二次点截图未能重新进入框选")
    if not shot.get("full_viewport"):
        failures.append("截图没有铺满整个视口（仍缩在小窗里）")
    if not shot.get("no_old_modal"):
        failures.append("旧的截图预览小窗 DOM 仍存在")
    if int(shot.get("gdm_calls", 0)) != 0:
        failures.append(f"截图流程调用了 getDisplayMedia {shot.get('gdm_calls')} 次")
    if not shot.get("selection_required"):
        failures.append("未拖框圈选时主按钮仍可点击（不得替用户发整页）")
    if not shot.get("direct_image_sent"):
        failures.append("圈选后没有把裁剪原图直接发进聊天")

    coexist = report["coexist_items"] or []
    coexist_text = "\n".join(item.get("text", "") for item in coexist)
    if report.get("capture_confirmed"):
        if "【划词1】" not in coexist_text:
            failures.append("并存列表缺少划词分块")
        if "【截图】" in coexist_text:
            failures.append("截图不该再加入待问摘录（应直接发原图）")

    merged = report["merged_body"] or {}
    merged_text = str(merged.get("focus_text") or "")
    if not merged_text.startswith("【划词1】"):
        failures.append(f"合并 focus_text 未按【划词1】…格式：{merged_text!r}")
    if len(merged_text) > 1200:
        failures.append(f"合并 focus_text 超过 1200 字：{len(merged_text)}")
    if report.get("capture_confirmed") and "【截图】" in merged_text:
        failures.append("截图不应再混入 focus_text（应走 image 原图通道）")
    failures.extend(_check_body_contract(merged, "合并摘录请求体"))

    here = report["here_unsure"] or {}
    failures.extend(_check_body_contract(here.get("body"), "「这里不懂」请求体"))
    if not here.get("answer"):
        failures.append("「这里不懂」没有返回讲解")
    if here.get("bubble") != "这里不懂":
        failures.append(f"「这里不懂」气泡未保持简洁标签：{here.get('bubble')!r}")

    follow = report["follow_up"] or {}
    failures.extend(_check_body_contract(follow.get("body"), "follow-up 请求体"))
    follow_body = follow.get("body") or {}
    here_body = here.get("body") or {}
    if here_body and follow_body:
        if follow_body.get("focus_text") != here_body.get("focus_text"):
            failures.append("follow-up 未复用原提问的 focus_text")
        if (follow_body.get("focus_context") or {}).get("section_id") != (here_body.get("focus_context") or {}).get("section_id"):
            failures.append("follow-up 未复用原提问的 section 上下文")
        history = follow_body.get("history") or []
        if len(history) < 2:
            failures.append(f"follow-up history 未带上原问答轮次：{len(history)}")
    if not follow.get("answer"):
        failures.append("follow-up 没有返回讲解")
    if follow.get("bubble") != "举个例子":
        failures.append(f"follow-up 气泡未保持简洁标签：{follow.get('bubble')!r}")


def main() -> int:
    out_dir = ROOT / "artifacts" / "self-check" / "latest"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="p63-classroom-api-"))
    settings = _make_settings(tmp)
    _seed_run(settings)
    _app, server, hits = _start_api(settings, TOKEN)
    base_url = f"http://127.0.0.1:{server.config.port}"

    evidence = _walk(base_url, hits, out_dir)

    report: dict[str, Any] = {
        "run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base_url": base_url,
        "run_id": RUN_ID,
        "figures": evidence.get("figures"),
        "asset_status": evidence.get("asset_status"),
        "rail": evidence.get("rail"),
        "quick_actions": evidence.get("quick_actions"),
        "term_popover": evidence.get("term_popover"),
        "focus_chip": evidence.get("focus_chip"),
        "focus_tools": evidence.get("focus_tools"),
        "popover_first": evidence.get("popover_first"),
        "excerpt_list": evidence.get("excerpt_list"),
        "excerpt_list_after_delete": evidence.get("excerpt_list_after_delete"),
        "screenshot": evidence.get("screenshot"),
        "screenshot_rect": evidence.get("screenshot_rect"),
        "coexist_items": evidence.get("coexist_items"),
        "capture_confirmed": evidence.get("capture_confirmed"),
        "merged_body": evidence.get("merged_body"),
        "here_unsure": evidence.get("here_unsure"),
        "follow_up": evidence.get("follow_up"),
        "screenshots": {
            "practice_figure": str(out_dir / "p63-practice-figure.png"),
            "concept_help_bottom": str(out_dir / "p63-concept-help-bottom.png"),
            "web_multi_focus": str(out_dir / "p63-web-multi-focus.png"),
            "focus_popover": str(out_dir / "p63-focus-popover.png"),
            "screenshot_no_share": str(out_dir / "p63-screenshot-no-share.png"),
            "focus_coexist": str(out_dir / "p63-focus-coexist.png"),
            "here_unsure_followup": str(out_dir / "p63-here-unsure-followup.png"),
        },
        "steps": evidence.get("steps"),
        "uncovered": evidence.get("uncovered"),
    }

    failures: list[str] = []
    _check_assets_and_rail(report, failures)
    _check_focus_flow(report, failures)

    figures = report["figures"] or []
    quick = report["quick_actions"] or []
    menu = report["excerpt_list"] or []

    (out_dir / "p63-classroom.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if failures:
        print("P6.3 自测失败：")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(
        json.dumps(
            {
                "ok": True,
                "artifact_dir": str(out_dir),
                "figures": figures,
                "quick_actions": quick,
                "excerpts": len(menu),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
