"""P6.3 review space self-check: bank view, PracticeCard actions/history, QuizCard,
FocusCard breakdown and the study-timer heartbeat hook.

Run from the repo root:

    .venv/Scripts/python.exe scripts/web_p63_review_check.py

Each run starts an isolated API on a free port with its own temp data dir (the
production 8788 service is untouched), seeds review items / answer history /
study sessions directly into the temp SQLite DB, then drives headless Chrome
over CDP against a temp Vite dist (``web/.p63-dist-review`` by default; override
with ``CLASSMATE_WEB_DIST``). The script never writes to ``web/dist``.

Coverage:
  1. Bank: four tabs with counts, search by question/concept/source, course and
     concept filters, 只看重点 / 只看没懂 chips, row badges, expand-more.
  2. PracticeCard: reveal explanation, answer history, flag toggles, the three
     actions (还没掌握 / 记住了 / 已掌握), held state keeps the item in the bank.
  3. QuizCard: custom picker, progress X/Y, options, graded result, final summary.
  4. FocusCard: auto/manual breakdown, by_source chips, 7-day bars and copy.
  5. Heartbeat: review-view heartbeat carries client_id + increasing seq + source.

Artifacts: ``artifacts/self-check/latest/`` (four PNGs + ``p63-review.json``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database

TOKEN = "p63-review-check-token"
OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"
DIST_DIR = Path(os.environ.get("CLASSMATE_WEB_DIST", str(ROOT / "web" / ".p63-dist-review")))

CHROME_CANDIDATES = (
    os.environ.get("CHROME_PATH", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe",
)

# Seeded review bank: 4 due today, 3 scheduled later, 2 mastered, 10 total.
# course/concept names are distinct so filter assertions are stable.
SEED_ITEMS = [
    {
        "key": "rev_tag", "course": "Go 进阶第1讲", "concept": "结构体tag",
        "question": "结构体 tag 的主要作用是什么？", "answer": "tag 写在字段标签里，决定序列化后的 JSON 键名。",
        "last_result": "wrong", "due_offset_days": -1, "starred": 0, "needs_work": 0,
        "times": 2, "correct": 1, "history": [("forgot", -2), ("remembered", -0.2)],
    },
    {
        "key": "rev_slice", "course": "Go 进阶第1讲", "concept": "切片原理",
        "question": "切片扩容发生在什么时候？", "answer": "容量不足时 append 会分配更大的底层数组并拷贝元素。",
        "last_result": "forgot", "due_offset_days": -1, "starred": 0, "needs_work": 1,
        "times": 1, "correct": 0, "history": [("forgot", -1)],
    },
    {
        "key": "rev_defer", "course": "Go 进阶第1讲", "concept": "defer 顺序",
        "question": "defer 语句按什么顺序执行？", "answer": "后进先出，函数返回前按注册的逆序执行。",
        "last_result": "wrong", "due_offset_days": -1, "starred": 0, "needs_work": 1,
        "times": 1, "correct": 0, "history": [],
    },
    {
        "key": "rev_goroutine", "course": "Go 进阶第2讲", "concept": "协程调度",
        "question": "协程调度由谁完成？", "answer": "Go 运行时的调度器在用户态完成 M:N 调度。",
        "last_result": "wrong", "due_offset_days": -1, "starred": 1, "needs_work": 0,
        "times": 1, "correct": 0, "history": [],
    },
    {
        "key": "rev_channel", "course": "Go 进阶第2讲", "concept": "通道通信",
        "question": "无缓冲通道的发送方会怎样？", "answer": "发送方会阻塞，直到有接收方就绪。",
        "last_result": "wrong", "due_offset_days": 3, "starred": 0, "needs_work": 0,
        "times": 0, "correct": 0, "history": [],
    },
    {
        "key": "rev_mutex", "course": "Go 进阶第2讲", "concept": "互斥锁",
        "question": "互斥锁保护的临界区应该放什么？", "answer": "只放共享状态的读写，避免阻塞 I/O 拉长持锁时间。",
        "last_result": "wrong", "due_offset_days": 5, "starred": 1, "needs_work": 0,
        "times": 0, "correct": 0, "history": [],
    },
    {
        "key": "rev_reflect", "course": "Go 进阶第3讲", "concept": "反射机制",
        "question": "反射可以在运行时做什么？", "answer": "动态读取字段类型、值并在允许时修改。",
        "last_result": "wrong", "due_offset_days": 7, "starred": 0, "needs_work": 0,
        "times": 0, "correct": 0, "history": [],
    },
    {
        "key": "rev_err", "course": "Go 进阶第1讲", "concept": "错误处理",
        "question": "error 值怎么判断是否相等？", "answer": "比较 error 接口持有的值与错误类型，必要时用 errors.Is。",
        "last_result": "mastered", "due_offset_days": None, "starred": 0, "needs_work": 0,
        "times": 4, "correct": 4, "history": [],
    },
    {
        "key": "rev_test", "course": "Go 进阶第3讲", "concept": "单元测试",
        "question": "表驱动测试的优点是什么？", "answer": "一组用例集中声明，新增场景只追加一行。",
        "last_result": "mastered", "due_offset_days": None, "starred": 0, "needs_work": 0,
        "times": 3, "correct": 3, "history": [],
    },
]

# Seeded study sessions so the FocusCard breakdown/by_source has real rows.
SEED_STUDY = [
    {"source": "classroom", "seconds": 600.0},
    {"source": "review", "seconds": 300.0},
    {"source": "quiz", "seconds": 120.0},
]

QUIZ_MOCK = {
    "run_id": "quiz_p63",
    "title": "Go 进阶小测",
    "course": "Go 进阶",
    "source_href": "",
    "questions": [
        {
            "key": "q1",
            "title": "结构体 tag",
            "prompt": "结构体 tag 的主要作用是什么？",
            "options": ["决定序列化后的键名", "控制内存对齐", "标记并发安全"],
            "certainty": "confirmed",
            "reason": "",
        }
    ],
}

GRADE_MOCK = {
    "correct": True,
    "verdict": "ok",
    "answer_index": 0,
    "answer_text": "决定序列化后的键名",
    "explanation": "tag 写在字段标签里，marshal 据此生成 JSON 键名。",
    "source_anchor": "结构体 tag 一节",
    "source_href": "",
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _ensure_dist() -> None:
    index = DIST_DIR / "index.html"
    if index.is_file():
        return
    web_dir = ROOT / "web"
    local_vite = web_dir / "node_modules" / ".bin" / "vite.cmd"
    if local_vite.is_file():
        cmd: list[str] = [str(local_vite), "build", "--outDir", str(DIST_DIR)]
        subprocess.run(cmd, cwd=web_dir, check=True, capture_output=True, text=True)
    else:
        subprocess.run(
            "npx vite build --outDir " + str(DIST_DIR),
            cwd=web_dir,
            check=True,
            capture_output=True,
            text=True,
            shell=True,
        )


def _rev_id(key: str) -> str:
    return f"rev_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def _seed_db(db: Database) -> None:
    now = datetime.now()
    conn = db.connect()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for item in SEED_ITEMS:
            due_at = (
                (now + timedelta(days=item["due_offset_days"])).isoformat(timespec="seconds")
                if item["due_offset_days"] is not None
                else None
            )
            conn.execute(
                "INSERT OR IGNORE INTO review_items "
                "(id, item_key, question, answer, concept, due_at, interval_days, ease, "
                "last_result, source_ref, source_title, starred, needs_work, times_reviewed, "
                "correct_count, last_reviewed_at, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _rev_id(item["key"]), item["key"], item["question"], item["answer"],
                    item["concept"], due_at, 1.0, 2.5, item["last_result"], item["key"],
                    item["course"], item["starred"], item["needs_work"], item["times"],
                    item["correct"], now.isoformat(timespec="seconds"),
                    now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds"),
                ),
            )
            for result, day_offset in item["history"]:
                created = (now + timedelta(days=day_offset)).isoformat(timespec="seconds")
                conn.execute(
                    "INSERT INTO review_answers (item_key, result, correct, source, detail_json, created_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (item["key"], result, 1 if result == "remembered" else 0, "review", "{}", created),
                )
        for index, study in enumerate(SEED_STUDY):
            started = now.isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO study_sessions "
                "(id, source, run_id, seconds, started_at, ended_at, dedupe_key, meta_json, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    f"study_seed_{index}", study["source"], "", study["seconds"], started,
                    started, f"seed-{study['source']}", "{}", started,
                ),
            )
    finally:
        conn.close()


def _study_rows(db: Database) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT source, seconds, dedupe_key, started_at FROM study_sessions ORDER BY started_at, id"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _start_api(settings: Settings, db: Database) -> tuple[Any, Any, list[dict[str, Any]]]:
    import uvicorn

    os.environ["CLASSMATE_WEB_DIST"] = str(DIST_DIR)
    app = create_app(settings, db, token=TOKEN, auto_import=False)

    # Replace the baseline quiz routes with deterministic mocks so the QuizCard
    # flow (options / grade / summary) does not depend on seeded notes.
    overridden = {"/api/v1/review/quiz", "/api/v1/review/quiz/grade"}
    app.router.routes = [r for r in app.router.routes if getattr(r, "path", "") not in overridden]

    hits: list[dict[str, Any]] = []

    @app.middleware("http")
    async def _recorder(request: Any, call_next: Any) -> Any:
        if request.method == "POST":
            body = await request.body()
            try:
                parsed: Any = json.loads(body or b"{}")
            except Exception:
                parsed = None
            hits.append({"path": request.url.path, "body": parsed})
        return await call_next(request)

    @app.post("/api/v1/review/quiz")
    def _quiz(_payload: dict[str, Any]) -> dict[str, Any]:
        return QUIZ_MOCK

    @app.post("/api/v1/review/quiz/grade")
    def _grade(_payload: dict[str, Any]) -> dict[str, Any]:
        return GRADE_MOCK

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
    return app, server, hits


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

    def eval(self, session_id: str, expression: str, await_promise: bool = True) -> Any:
        result = self._call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": await_promise},
            session_id=session_id,
        )
        if result.get("exceptionDetails"):
            raise RuntimeError(f"JS 错误: {result['exceptionDetails']}")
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
            "--window-size=1440,1000",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _open_browser(base_url: str) -> tuple[_Cdp, str, subprocess.Popen[Any]]:
    debug_port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="p63-review-profile-"))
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
    # Shorten the heartbeat interval for the run, then reload so the hook reads it.
    cdp._call(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": "window.__CLASSMATE_HEARTBEAT_INTERVAL__ = 1500;"},
        session_id=session_id,
    )
    cdp._call("Page.reload", {"ignoreCache": True}, session_id=session_id)
    # Wait for React hydration so the first navigation click is not lost.
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if cdp.eval(session_id, "!!document.querySelector('.nav button')"):
            break
        time.sleep(0.3)
    return cdp, session_id, proc


def _close_browser(cdp: _Cdp, proc: subprocess.Popen[Any]) -> None:
    cdp.close()
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


def _as_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            return json.loads(raw)
        except Exception:
            return {}
    return {}


def _wait_bank(cdp: _Cdp, session_id: str, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        raw = cdp.eval(
            session_id,
            """
            (() => ({
              hasBank: !!document.querySelector('.bank-card'),
              rows: document.querySelectorAll('.bank-row').length,
              text: document.body.innerText || '',
            }))()
            """,
        )
        last = _as_dict(raw)
        if last.get("hasBank") and last.get("rows", 0) > 0:
            return last
        time.sleep(0.4)
    return last


_BANK_JS = r"""
(() => {
  const tabs = [...document.querySelectorAll('.bank-tab')].map(b => ({
    label: [...b.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim(),
    active: b.classList.contains('active'),
    count: b.querySelector('.bank-tab-count')?.textContent.trim() || '',
  }));
  const rows = [...document.querySelectorAll('.bank-row')].map(r => ({
    title: r.querySelector('.bank-row-title')?.textContent.trim() || '',
    meta: r.querySelector('.bank-row-meta')?.textContent.trim() || '',
    badges: [...r.querySelectorAll('.bank-badge')].map(x => x.textContent.trim()),
    action: r.querySelector('.bank-row-action')?.textContent.trim()
      || r.querySelector('.bank-reopen')?.textContent.trim() || '',
  }));
  const filters = {
    search: !!document.querySelector('.bank-search input'),
    course: !!document.querySelector('select[aria-label="按课程筛选"]'),
    concept: !!document.querySelector('select[aria-label="按概念筛选"]'),
    chips: [...document.querySelectorAll('.bank-chip')].map(c => c.textContent.trim()),
    expand: document.querySelector('.bank-expand')?.textContent.trim() || '',
  };
  return { tabs, rows, filters, rowCount: rows.length };
})()
"""

_PRACTICE_JS = r"""
(() => {
  const card = document.querySelector('article[aria-label="正在练"]');
  if (!card) return null;
  const buttons = [...card.querySelectorAll('button')].map(b => (b.textContent || '').trim());
  const history = [...card.querySelectorAll('.practice-history li, section .space-y-1 li')]
    .map(li => li.textContent.trim());
  return {
    text: card.textContent.trim(),
    buttons,
    history,
    hasReveal: card.textContent.includes('解析 / 参考'),
    meta: card.querySelector('.mt-3')?.textContent.trim() || '',
  };
})()
"""

_FOCUS_JS = r"""
(() => {
  const card = document.querySelector('article[aria-label="专注统计"]');
  if (!card) return null;
  return {
    text: card.textContent.trim(),
    chips: [...card.querySelectorAll('.focus-chip')].map(c => c.textContent.trim()),
    bars: card.querySelectorAll('[aria-label="近 7 天专注时长"] > div').length,
  };
})()
"""


def _bank_snapshot(cdp: _Cdp, session_id: str) -> dict[str, Any]:
    return _as_dict(cdp.eval(session_id, _BANK_JS))


def _wait_practice_revealed(cdp: _Cdp, session_id: str, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ready = cdp.eval(
            session_id,
            "!!document.querySelector('article[aria-label=\"正在练\"] section, article[aria-label=\"正在练\"] .space-y-4')",
        )
        if ready:
            return True
        time.sleep(0.2)
    return False


def _click_nav(cdp: _Cdp, session_id: str, label: str) -> None:
    cdp.eval(
        session_id,
        f"""
        (() => {{
          const btn = [...document.querySelectorAll('.nav button')]
            .find(b => (b.textContent || '').trim() === {json.dumps(label)});
          btn?.click();
        }})()
        """,
    )


def _set_search(cdp: _Cdp, session_id: str, query: str) -> None:
    cdp.eval(
        session_id,
        f"""
        (() => {{
          const input = document.querySelector('.bank-search input');
          if (!input) return;
          const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
          setter.call(input, {json.dumps(query)});
          input.dispatchEvent(new Event('input', {{ bubbles: true }}));
        }})()
        """,
    )


def _set_select(cdp: _Cdp, session_id: str, label: str, value: str) -> None:
    cdp.eval(
        session_id,
        f"""
        (() => {{
          const sel = document.querySelector('select[aria-label={json.dumps(label)}]');
          if (!sel) return;
          const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
          setter.call(sel, {json.dumps(value)});
          sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
        }})()
        """,
    )


def _click_bank_tab(cdp: _Cdp, session_id: str, label: str) -> None:
    cdp.eval(
        session_id,
        f"""
        (() => {{
          const btn = [...document.querySelectorAll('.bank-tab')]
            .find(b => (b.textContent || '').trim().startsWith({json.dumps(label)}));
          btn?.click();
        }})()
        """,
    )


def _click_chip(cdp: _Cdp, session_id: str, label: str) -> None:
    cdp.eval(
        session_id,
        f"""
        (() => {{
          const chip = [...document.querySelectorAll('.bank-chip')]
            .find(c => (c.textContent || '').includes({json.dumps(label)}));
          chip?.click();
        }})()
        """,
    )


def _click_row(cdp: _Cdp, session_id: str, title_contains: str) -> bool:
    return bool(
        cdp.eval(
            session_id,
            f"""
            (() => {{
              const row = [...document.querySelectorAll('.bank-row')].find(r =>
                (r.querySelector('.bank-row-title')?.textContent || '').includes({json.dumps(title_contains)}));
              if (!row) return false;
              row.click();
              return true;
            }})()
            """,
        )
    )


def _click_practice_button(cdp: _Cdp, session_id: str, label: str) -> bool:
    return bool(
        cdp.eval(
            session_id,
            f"""
            (() => {{
              const card = document.querySelector('article[aria-label="正在练"]');
              if (!card) return false;
              const btn = [...card.querySelectorAll('button')]
                .find(b => (b.textContent || '').trim().includes({json.dumps(label)}));
              if (!btn) return false;
              btn.click();
              return true;
            }})()
            """,
        )
    )


def _toast(cdp: _Cdp, session_id: str) -> str:
    raw = cdp.eval(session_id, "document.querySelector('.toast')?.textContent.trim() || ''")
    return str(raw or "")


def _walk_bank(cdp: _Cdp, session_id: str, evidence: dict[str, Any]) -> None:
    initial = _bank_snapshot(cdp, session_id)
    evidence["bank_initial"] = initial
    (OUT_DIR / "p63-review-bank.png").write_bytes(cdp.screenshot(session_id))

    # Filters apply inside the current tab; switch to 全部题库 for cross-group checks.
    _click_bank_tab(cdp, session_id, "全部题库")
    time.sleep(0.3)

    _set_search(cdp, session_id, "切片")
    time.sleep(0.3)
    evidence["search_slice"] = _bank_snapshot(cdp, session_id)
    _set_search(cdp, session_id, "")
    time.sleep(0.2)

    _set_select(cdp, session_id, "按课程筛选", "Go 进阶第2讲")
    time.sleep(0.2)
    evidence["filter_course"] = _bank_snapshot(cdp, session_id)
    _set_select(cdp, session_id, "按课程筛选", "")
    time.sleep(0.2)

    _set_select(cdp, session_id, "按概念筛选", "通道通信")
    time.sleep(0.2)
    evidence["filter_concept"] = _bank_snapshot(cdp, session_id)
    _set_select(cdp, session_id, "按概念筛选", "")
    time.sleep(0.2)

    _click_chip(cdp, session_id, "只看重点")
    time.sleep(0.2)
    evidence["filter_starred"] = _bank_snapshot(cdp, session_id)
    _click_chip(cdp, session_id, "只看重点")
    time.sleep(0.2)
    _click_chip(cdp, session_id, "只看没懂")
    time.sleep(0.2)
    evidence["filter_needs_work"] = _bank_snapshot(cdp, session_id)
    _click_chip(cdp, session_id, "只看没懂")
    time.sleep(0.2)

    _click_bank_tab(cdp, session_id, "已掌握")
    time.sleep(0.3)
    evidence["tab_mastered"] = _bank_snapshot(cdp, session_id)
    _click_bank_tab(cdp, session_id, "今日待复习")
    time.sleep(0.3)


def _walk_practice(cdp: _Cdp, session_id: str, hits: list[dict[str, Any]], evidence: dict[str, Any]) -> None:
    evidence["practice_initial"] = _as_dict(cdp.eval(session_id, _PRACTICE_JS))
    if not _click_practice_button(cdp, session_id, "看解析"):
        evidence["uncovered"].append("未找到「看解析」按钮")
    revealed = _wait_practice_revealed(cdp, session_id)
    if not revealed:
        evidence["uncovered"].append("「看解析」后解析区未展开")
    time.sleep(0.2)
    evidence["practice_revealed"] = _as_dict(cdp.eval(session_id, _PRACTICE_JS))

    before_flag = len(hits)
    _click_practice_button(cdp, session_id, "重点")
    time.sleep(0.6)
    evidence["flag_hits"] = [h for h in hits[before_flag:] if "/flag" in h["path"]]

    before_attempt = len(hits)
    if _click_practice_button(cdp, session_id, "记住了"):
        time.sleep(0.7)
        evidence["toast_remembered"] = _toast(cdp, session_id)
        evidence["practice_remembered"] = _as_dict(cdp.eval(session_id, _PRACTICE_JS))
        evidence["bank_after_remembered"] = _bank_snapshot(cdp, session_id)
        evidence["attempt_hits"] = [h for h in hits[before_attempt:] if "/attempt" in h["path"]]
        (OUT_DIR / "p63-review-history.png").write_bytes(cdp.screenshot(session_id))
        _click_practice_button(cdp, session_id, "下一题")
        time.sleep(0.3)
    else:
        evidence["uncovered"].append("未找到「记住了」按钮")

    _click_bank_tab(cdp, session_id, "今日待复习")
    time.sleep(0.2)
    if _click_row(cdp, session_id, "切片扩容"):
        time.sleep(0.3)
        _click_practice_button(cdp, session_id, "看解析")
        _wait_practice_revealed(cdp, session_id)
        time.sleep(0.2)
        before_forgot = len(hits)
        _click_practice_button(cdp, session_id, "还没掌握")
        time.sleep(0.7)
        evidence["toast_forgot"] = _toast(cdp, session_id)
        evidence["forgot_hits"] = [h for h in hits[before_forgot:] if h["path"].endswith(("/attempt", "/flag"))]

    _click_bank_tab(cdp, session_id, "今日待复习")
    time.sleep(0.2)
    if _click_row(cdp, session_id, "defer 语句"):
        time.sleep(0.3)
        _click_practice_button(cdp, session_id, "看解析")
        _wait_practice_revealed(cdp, session_id)
        time.sleep(0.2)
        before_mastered = len(hits)
        _click_practice_button(cdp, session_id, "已掌握")
        time.sleep(0.7)
        evidence["toast_mastered"] = _toast(cdp, session_id)
        evidence["mastered_hits"] = [h for h in hits[before_mastered:] if "/mastered" in h["path"]]
    _click_bank_tab(cdp, session_id, "已掌握")
    time.sleep(0.3)
    evidence["tab_mastered_after"] = _bank_snapshot(cdp, session_id)


def _walk_quiz(cdp: _Cdp, session_id: str, evidence: dict[str, Any]) -> None:
    evidence["quiz_setup"] = _as_dict(
        cdp.eval(
            session_id,
            """
            (() => {
              const card = document.querySelector('article[aria-label="知识小测"]');
              if (!card) return null;
              return {
                hasIcon: !!card.querySelector('.quiz-head-icon'),
                picker: !!card.querySelector('.quiz-picker-button'),
                start: [...card.querySelectorAll('button')].some(b => (b.textContent||'').includes('开始小测')),
              };
            })()
            """,
        )
    )
    cdp.eval(
        session_id,
        """
        (() => {
          const card = document.querySelector('article[aria-label="知识小测"]');
          const btn = [...card.querySelectorAll('button')].find(b => (b.textContent||'').includes('开始小测'));
          btn?.click();
        })()
        """,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if cdp.eval(session_id, "!!document.querySelector('.quiz-body')"):
            break
        time.sleep(0.3)
    evidence["quiz_question"] = _as_dict(
        cdp.eval(
            session_id,
            """
            (() => {
              const body = document.querySelector('.quiz-body');
              if (!body) return null;
              return {
                progress: body.querySelector('.quiz-progress-row')?.textContent.trim() || '',
                options: body.querySelectorAll('.quiz-options button, .grid.gap-2 button').length,
                prompt: body.querySelector('p')?.textContent.trim() || '',
              };
            })()
            """,
        )
    )
    cdp.eval(
        session_id,
        """
        (() => {
          const option = [...document.querySelectorAll('.quiz-body button')]
            .find(b => /^[ABC]/.test((b.textContent||'').trim()));
          option?.click();
        })()
        """,
    )
    time.sleep(0.3)
    cdp.eval(
        session_id,
        """
        (() => {
          const submit = [...document.querySelectorAll('.quiz-body button')]
            .find(b => (b.textContent||'').includes('提交答案'));
          submit?.click();
        })()
        """,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if cdp.eval(session_id, "!!document.querySelector('.quiz-result')"):
            break
        time.sleep(0.3)
    evidence["quiz_result"] = _as_dict(
        cdp.eval(
            session_id,
            """
            (() => {
              const r = document.querySelector('.quiz-result');
              if (!r) return null;
              return { text: r.textContent.trim() };
            })()
            """,
        )
    )
    cdp.eval(session_id, "document.querySelector('article[aria-label=\"知识小测\"]')?.scrollIntoView()")
    time.sleep(0.3)
    (OUT_DIR / "p63-quiz-card.png").write_bytes(cdp.screenshot(session_id))
    cdp.eval(
        session_id,
        """
        (() => {
          const btn = [...document.querySelectorAll('.quiz-result button')]
            .find(b => (b.textContent||'').includes('完成这组'));
          btn?.click();
        })()
        """,
    )
    time.sleep(0.5)
    evidence["quiz_summary"] = _as_dict(
        cdp.eval(
            session_id,
            """
            (() => {
              const s = document.querySelector('.quiz-summary');
              return s ? { text: s.textContent.trim() } : null;
            })()
            """,
        )
    )


def _walk_focus(cdp: _Cdp, session_id: str, evidence: dict[str, Any]) -> None:
    evidence["focus"] = _as_dict(cdp.eval(session_id, _FOCUS_JS))
    cdp.eval(session_id, "document.querySelector('article[aria-label=\"专注统计\"]')?.scrollIntoView()")
    time.sleep(0.3)
    (OUT_DIR / "p63-study-stats.png").write_bytes(cdp.screenshot(session_id))


def _walk(base_url: str, hits: list[dict[str, Any]], db: Database) -> dict[str, Any]:
    evidence: dict[str, Any] = {"steps": [], "uncovered": []}
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url)
        _click_nav(cdp, session_id, "复盘")
        _wait_bank(cdp, session_id)
        # Settle: wait for BankCard listeners to attach before driving clicks.
        time.sleep(1.5)

        _walk_bank(cdp, session_id, evidence)
        _walk_practice(cdp, session_id, hits, evidence)
        _walk_quiz(cdp, session_id, evidence)
        _walk_focus(cdp, session_id, evidence)

        time.sleep(2.0)
        evidence["heartbeat_hits"] = [h for h in hits if "/study/heartbeat" in h["path"]]
        evidence["study_rows"] = _study_rows(db)
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
    return evidence


def _counts(snapshot: dict[str, Any]) -> dict[str, int]:
    return {t["label"]: int(t["count"] or 0) for t in snapshot.get("tabs", [])}


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _ensure_dist()

    tmp = Path(tempfile.mkdtemp(prefix="p63-review-api-"))
    settings = Settings(root=tmp, data_dir=tmp / "data")
    db = Database(Path(settings.data_dir) / "classmate.db")
    db.initialize()
    _seed_db(db)

    _, server, hits = _start_api(settings, db)
    base_url = f"http://127.0.0.1:{server.config.port}"

    evidence = _walk(base_url, hits, db)
    failures: list[str] = []

    # 1. Bank tabs + counts.
    initial = evidence.get("bank_initial") or {}
    tabs = [t["label"] for t in initial.get("tabs", [])]
    for label in ("今日待复习", "稍后复习", "已掌握", "全部题库"):
        if label not in tabs:
            failures.append(f"题库缺少分组标签「{label}」")
    counts = _counts(initial)
    if counts.get("今日待复习") != 4:
        failures.append(f"今日待复习应为 4 道，实际 {counts.get('今日待复习')}")
    if counts.get("稍后复习") != 3:
        failures.append(f"稍后复习应为 3 道，实际 {counts.get('稍后复习')}")
    if counts.get("已掌握") != 2:
        failures.append(f"已掌握应为 2 道，实际 {counts.get('已掌握')}")
    if counts.get("全部题库") != 9:
        failures.append(f"全部题库应为 9 道，实际 {counts.get('全部题库')}")
    if not initial.get("filters", {}).get("search"):
        failures.append("题库缺少搜索框")
    if not initial.get("filters", {}).get("course"):
        failures.append("题库缺少课程筛选")
    if not initial.get("filters", {}).get("concept"):
        failures.append("题库缺少概念筛选")

    search = evidence.get("search_slice") or {}
    if search.get("rowCount") != 1 or "切片" not in (search.get("rows", [{}])[0].get("title", "")):
        failures.append(f"搜索「切片」应命中 1 道切片题，实际 {search.get('rowCount')}")

    course = evidence.get("filter_course") or {}
    if course.get("rowCount") != 3:
        failures.append(f"课程筛选「Go 进阶第2讲」应 3 道，实际 {course.get('rowCount')}")

    concept = evidence.get("filter_concept") or {}
    if concept.get("rowCount") != 1:
        failures.append(f"概念筛选「通道通信」应命中 1 道，实际 {concept.get('rowCount')}")

    starred = evidence.get("filter_starred") or {}
    if starred.get("rowCount") != 2:
        failures.append(f"只看重点应 2 道，实际 {starred.get('rowCount')}")
    needs_work = evidence.get("filter_needs_work") or {}
    if needs_work.get("rowCount") != 2:
        failures.append(f"只看没懂应 2 道，实际 {needs_work.get('rowCount')}")

    # 2. PracticeCard.
    revealed = evidence.get("practice_revealed") or {}
    if not revealed.get("hasReveal"):
        failures.append("点「看解析」后未展开「解析 / 参考」")
    if not revealed.get("history"):
        failures.append("练习卡片缺少作答历史记录")

    flag_hits = evidence.get("flag_hits") or []
    if not flag_hits or flag_hits[0].get("body", {}).get("starred") is not True:
        failures.append("重点开关未调用 /flag 且 starred=true")

    remembered = evidence.get("practice_remembered") or {}
    if "记住" not in (evidence.get("toast_remembered") or ""):
        failures.append("「记住了」toast 未反馈下次复习安排")
    if "下一题" not in (remembered.get("buttons") or []):
        failures.append("「记住了」后未出现「下一题」接续按钮")
    bank_after = evidence.get("bank_after_remembered") or {}
    if bank_after.get("rowCount", 0) < 1:
        failures.append("「记住了」后题目从题库丢失（应保留在列表）")

    forgot = evidence.get("forgot_hits") or []
    attempt_forgot = [h for h in forgot if "/attempt" in h["path"]]
    flag_forgot = [h for h in forgot if "/flag" in h["path"]]
    if not attempt_forgot or attempt_forgot[0].get("body", {}).get("result") != "forgot":
        failures.append("「还没掌握」未提交 result=forgot")
    if not flag_forgot or flag_forgot[0].get("body", {}).get("needs_work") is not True:
        failures.append("「还没掌握」未同步标记 needs_work=true")

    mastered = evidence.get("mastered_hits") or []
    if not mastered or mastered[0].get("body", {}).get("mastered") is not True:
        failures.append("「已掌握」未调用 /mastered 且 mastered=true")
    mastered_tab = evidence.get("tab_mastered_after") or {}
    reopened = [r for r in mastered_tab.get("rows", []) if r.get("action") == "重新加入"]
    if not reopened:
        failures.append("已掌握分组缺少「重新加入」回看入口")

    # 3. QuizCard.
    quiz_setup = evidence.get("quiz_setup") or {}
    if not quiz_setup.get("hasIcon"):
        failures.append("小测卡片缺少标题图标")
    if not quiz_setup.get("picker"):
        failures.append("小测卡片缺少自定义课程选择器")
    if not quiz_setup.get("start"):
        failures.append("小测卡片缺少「开始小测」按钮")
    question = evidence.get("quiz_question") or {}
    if "第 1 / 1 题" not in question.get("progress", ""):
        failures.append(f"小测进度未显示 X/Y：{question.get('progress')!r}")
    if question.get("options", 0) < 3:
        failures.append(f"小测选项不足 3 个，实际 {question.get('options')}")
    result = evidence.get("quiz_result") or {}
    if "答对了" not in result.get("text", ""):
        failures.append("批改结果未展示答对状态与解析")
    summary = evidence.get("quiz_summary") or {}
    if "答对 1 / 1" not in summary.get("text", ""):
        failures.append(f"小测完成汇总未保留得分：{summary.get('text')!r}")

    # 4. FocusCard.
    focus = evidence.get("focus") or {}
    focus_text = focus.get("text", "")
    if "自动计时" not in focus_text or "仅页面在前台" not in focus_text:
        failures.append("专注统计缺少自动计时说明文案")
    chips = focus.get("chips", [])
    if not any("自动" in c for c in chips):
        failures.append("专注统计缺少自动时长 breakdown")
    if not any("手动" in c for c in chips):
        failures.append("专注统计缺少手动时长 breakdown")
    if int(focus.get("bars", 0)) != 7:
        failures.append(f"近 7 天柱状应为 7 根，实际 {focus.get('bars')}")

    # 5. Heartbeat. (QuizCard overrides source to quiz while the quiz runs; the
    #    review-page beats must still land with source=review before that.)
    beats = evidence.get("heartbeat_hits") or []
    if not beats:
        failures.append("复盘页未产生学习心跳")
    else:
        bodies = [b["body"] for b in beats if isinstance(b["body"], dict)]
        if any(not b.get("client_id") for b in bodies):
            failures.append("心跳缺少 client_id")
        seqs = [b.get("seq") for b in bodies if isinstance(b.get("seq"), int)]
        if len(seqs) < 2 or seqs != sorted(seqs):
            failures.append(f"心跳 seq 未递增幂等：{seqs}")
        if not any(b.get("source") == "review" for b in bodies):
            failures.append(f"复盘页缺少 source=review 心跳，实际 {[b.get('source') for b in bodies]}")
    study_rows = evidence.get("study_rows") or []
    review_rows = [r for r in study_rows if r["source"] == "review"]
    if not review_rows:
        failures.append("study_sessions 未落库复盘心跳记录")
    else:
        dedupe = [r["dedupe_key"] for r in review_rows if r["dedupe_key"]]
        if not dedupe:
            failures.append("心跳落库缺少 client_id:seq 去重键")

    report = {
        "run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "viewport": {"width": 1440, "height": 1000},
        "web_dist": str(DIST_DIR),
        "scenarios": evidence,
        "failures": failures,
        "ok": not failures,
    }
    (OUT_DIR / "p63-review.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if failures:
        print("P6.3 复盘自测失败：")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(json.dumps({"ok": True, "artifact_dir": str(OUT_DIR), "dist": str(DIST_DIR)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
