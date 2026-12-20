"""P6.2 今日学习台与课程书架 self-check (B6 + 批注批次 C).

Run from the repo root:

    .venv/Scripts/python.exe scripts/web_p62_today_check.py

Each scenario starts an isolated API on a free port with its own temp data dir
(the production 8788 service is untouched), then drives headless Chrome over
CDP. The built SPA is served from a temp dist (``web/.p62-dist-today`` by
default); override with ``CLASSMATE_WEB_DIST``.

Coverage:
  1. Empty shelf: still renders the "添加第一门课" card and a head
     ``+ 添加课程`` button that opens the ImportDrawer.
  2. One active course: course name shows once (no stacked repeat), the
     leaf ``display_title`` lands in the card title; clicking the card body
     only selects (no classroom jump); only the explicit "进入课堂" button
     opens the classroom view.
  3. Many courses: default 6 cards + expand button; search by title/leaf;
     filter tabs 全部/进行中/已完成/已归档; pinned-first ordering with
     localStorage persistence across reload; archive removes from 全部 and
     restores on unarchive.
  4. Responsive: no horizontal overflow at 1440 / 768 / 390 widths.

Artifacts: ``artifacts/self-check/latest/`` (four PNGs + ``p62-today.json``).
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

TOKEN = "p62-today-check-token"
OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"
DIST_DIR = Path(os.environ.get("CLASSMATE_WEB_DIST", ROOT / "web" / ".p62-dist-today"))

CHROME_CANDIDATES = (
    os.environ.get("CHROME_PATH", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe",
)

# 12 seeded courses: index 0 is the pinned target, index 11 the archived one,
# index 2 is completed. Leaf names are distinct so search assertions are stable.
COURSE_TOPICS = [
    "结构体tag",
    "切片原理",
    "并发协程",
    "通道通信",
    "接口断言",
    "错误处理",
    "反射机制",
    "上下文取消",
    "单元测试",
    "性能调优",
    "依赖管理",
    "模块组织",
]
PINNED_INDEX = 0
ARCHIVED_INDEX = 11
COMPLETED_INDEX = 2
PAGE_SIZE = 6


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _ensure_dist() -> None:
    index = DIST_DIR / "index.html"
    if index.is_file():
        return
    web_dir = ROOT / "web"
    subprocess.run(
        ["npx", "vite", "build", "--outDir", str(DIST_DIR)],
        cwd=web_dir,
        check=True,
        capture_output=True,
        text=True,
    )


def _seed_run(
    settings: Settings,
    run_id: str,
    *,
    course: str,
    full_title: str,
    duration: float,
    position: float,
    minute: int,
) -> None:
    folder = Path(settings.data_dir) / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps(
            {"title": full_title, "course": course, "duration": duration, "sections": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n", encoding="utf-8")
    (folder / "ui_state.json").write_text(
        json.dumps(
            {"t": position, "updated_at": f"2026-12-19T10:{minute:02d}:00", "source": "ui", "playing": False},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # list_courses sorts by folder mtime; pin it explicitly so seed order is stable.
    ts = 1_766_000_000 + minute * 60
    os.utime(folder, (ts, ts))


def _seed_many(settings: Settings) -> list[dict[str, str]]:
    courses: list[dict[str, str]] = []
    for index, topic in enumerate(COURSE_TOPICS):
        course = f"Go进阶第{index + 1}讲"
        full_title = f"{course} p{index + 1} {topic}"
        duration = 300.0
        position = duration if index == COMPLETED_INDEX else duration * 0.4
        run_id = f"run_many_{index + 1:02d}"
        _seed_run(
            settings,
            run_id,
            course=course,
            full_title=full_title,
            duration=duration,
            position=position,
            minute=11 - index,
        )
        # Backend groups by bvid or title; with no bvid the course id is the title.
        courses.append({"run_id": run_id, "id": course, "course": course, "leaf": topic})
    return courses


def _start_api() -> tuple[Any, Any, str, Settings]:
    os.environ["CLASSMATE_WEB_DIST"] = str(DIST_DIR)
    tmp = Path(tempfile.mkdtemp(prefix="p62-today-api-"))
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

    def resize(self, session_id: str, width: int, height: int) -> None:
        self._call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 768},
            session_id=session_id,
        )

    def reload(self, session_id: str) -> None:
        self._call("Page.reload", {"ignoreCache": True}, session_id=session_id)


def _launch_chrome(debug_port: int, profile: Path, width: int, height: int) -> subprocess.Popen[Any]:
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
            f"--window-size={width},{height}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _open_browser(base_url: str, width: int = 1440, height: int = 900) -> tuple[_Cdp, str, subprocess.Popen[Any]]:
    debug_port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="p62-today-profile-"))
    proc = _launch_chrome(debug_port, profile, width, height)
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


def _as_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            return json.loads(raw)
        except Exception:
            return {}
    return {}


def _wait_shelf(cdp: _Cdp, session_id: str, min_cards: int = 0, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        raw = cdp.eval(
            session_id,
            """
            (() => {
              const shelf = document.querySelector('.shelf');
              const cards = document.querySelectorAll('.course-card');
              return {
                hasShelf: !!shelf,
                cardCount: cards.length,
                text: document.body.innerText || '',
              };
            })()
            """,
        )
        last = _as_dict(raw)
        if last.get("hasShelf") and last.get("cardCount", 0) >= min_cards and len(last.get("text", "")) > 20:
            return last
        time.sleep(0.4)
    return last


_SNAPSHOT_JS = r"""
(() => {
  const shelf = document.querySelector('.shelf');
  const cards = [...document.querySelectorAll('.course-card')];
  const continueCard = document.querySelector('.continue-card');
  const headAdd = [...document.querySelectorAll('.shelf-head button')]
    .find((b) => (b.textContent || '').includes('添加课程'));
  const tabs = [...document.querySelectorAll('.shelf-tabs button')].map((b) => ({
    label: (b.textContent || '').trim(),
    active: b.classList.contains('active'),
  }));
  const expand = document.querySelector('.shelf-expand');
  const drawer = document.querySelector('.import-drawer');
  const classroom = document.querySelector('.classroom-shell');
  const continueMeta = continueCard?.querySelector('.meta')?.textContent.trim() || '';
  const continueTitle = continueCard?.querySelector('h2')?.textContent.trim() || '';
  const continueText = continueCard?.textContent || '';
  const cardData = cards.map((card) => {
    const title = card.querySelector('.cover-title')?.textContent.trim() || '';
    const leaf = card.querySelector('.cover-meta span:first-child')?.textContent.trim() || '';
    const actions = [...card.querySelectorAll('.shelf-action')].map((b) => (b.textContent || '').trim());
    const open = !!card.querySelector('.shelf-open');
    return { title, leaf, actions, open, selected: card.classList.contains('selected') };
  });
  return {
    hasShelf: !!shelf,
    cardCount: cards.length,
    cards: cardData,
    headAdd: !!headAdd,
    tabs,
    expandText: expand ? expand.textContent.trim() : '',
    drawerOpen: !!drawer,
    classroomOpen: !!classroom,
    continueMeta,
    continueTitle,
    continueText,
  };
})()
"""


def _snapshot(cdp: _Cdp, session_id: str) -> dict[str, Any]:
    return _as_dict(cdp.eval(session_id, _SNAPSHOT_JS))


def _click_card_action(cdp: _Cdp, session_id: str, card_index: int, label: str) -> bool:
    return bool(
        cdp.eval(
            session_id,
            f"""
            (() => {{
              const card = document.querySelectorAll('.course-card')[{card_index}];
              if (!card) return false;
              const btn = [...card.querySelectorAll('.shelf-action')]
                .find((b) => (b.textContent || '').includes({json.dumps(label)}));
              if (!btn) return false;
              btn.click();
              return true;
            }})()
            """,
        )
    )


def _click_card_open(cdp: _Cdp, session_id: str, card_index: int) -> bool:
    return bool(
        cdp.eval(
            session_id,
            f"""
            (() => {{
              const card = document.querySelectorAll('.course-card')[{card_index}];
              const btn = card?.querySelector('.shelf-open');
              if (!btn) return false;
              btn.click();
              return true;
            }})()
            """,
        )
    )


def _set_search(cdp: _Cdp, session_id: str, query: str) -> None:
    cdp.eval(
        session_id,
        f"""
        (() => {{
          const input = document.querySelector('.shelf-search input');
          if (!input) return;
          const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
          setter.call(input, {json.dumps(query)});
          input.dispatchEvent(new Event('input', {{ bubbles: true }}));
        }})()
        """,
    )


def _click_tab(cdp: _Cdp, session_id: str, label: str) -> None:
    cdp.eval(
        session_id,
        f"""
        (() => {{
          const btn = [...document.querySelectorAll('.shelf-tabs button')]
            .find((b) => (b.textContent || '').trim() === {json.dumps(label)});
          btn?.click();
        }})()
        """,
    )


def _measure_overflow(cdp: _Cdp, session_id: str) -> dict[str, Any]:
    return cdp.eval(
        session_id,
        """
        (() => ({
          innerW: window.innerWidth,
          scrollW: document.documentElement.scrollWidth,
          overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
        }))()
        """,
    ) or {}


def _local_storage(cdp: _Cdp, session_id: str) -> dict[str, Any]:
    raw = cdp.eval(session_id, "window.localStorage.getItem('classmate.shelf.v1') || ''")
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def scenario_empty() -> tuple[list[str], dict[str, Any]]:
    failures: list[str] = []
    _, server, base_url, _settings = _start_api()
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url)
        _wait_shelf(cdp, session_id, min_cards=0)
        snap = _snapshot(cdp, session_id)

        if not snap["hasShelf"]:
            failures.append("空课程：书架 section 未渲染")
        if snap["cardCount"] != 0:
            failures.append(f"空课程：应无课程卡片，实际 {snap['cardCount']}")
        if "添加第一门课" not in (cdp.eval(session_id, "document.querySelector('.shelf-empty-card')?.textContent || ''") or ""):
            failures.append("空课程：缺少「添加第一门课」卡片")
        if not snap["headAdd"]:
            failures.append("空课程：头部缺少「+ 添加课程」按钮")

        # Head button opens the ImportDrawer.
        cdp.eval(
            session_id,
            "[...document.querySelectorAll('.shelf-head button')].find(b => (b.textContent||'').includes('添加课程'))?.click()",
        )
        time.sleep(0.4)
        after = _snapshot(cdp, session_id)
        if not after["drawerOpen"]:
            failures.append("空课程：点击「添加课程」未打开 ImportDrawer")

        shot = OUT_DIR / "p62-today-empty-shelf.png"
        shot.write_bytes(cdp.screenshot(session_id))
        evidence = {
            "passed": not failures,
            "checks": {
                "shelf_rendered": snap["hasShelf"],
                "no_cards": snap["cardCount"] == 0,
                "empty_add_card": "添加第一门课" in (cdp.eval(session_id, "document.querySelector('.shelf-empty-card')?.textContent || ''") or ""),
                "head_add_button": snap["headAdd"],
                "drawer_opens": after["drawerOpen"],
            },
            "screenshot": str(shot),
        }
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
        server.should_exit = True
    return failures, evidence


def scenario_one_course() -> tuple[list[str], dict[str, Any]]:
    failures: list[str] = []
    _, server, base_url, settings = _start_api()
    course = "8小时带你快速入门Go语言"
    full_title = f"{course} p17 17.结构体tag"
    _seed_run(settings, "run_go", course=course, full_title=full_title, duration=300.0, position=120.0, minute=5)
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        cdp, session_id, proc = _open_browser(base_url)
        _wait_shelf(cdp, session_id, min_cards=1)
        snap = _snapshot(cdp, session_id)

        if snap["continueTitle"] != "17. 结构体tag":
            failures.append(f"单课：继续卡片标题应为叶节名「17. 结构体tag」，实际 {snap['continueTitle']!r}")
        course_count = snap["continueText"].count(course)
        if course_count != 1:
            failures.append(f"单课：课程名在继续卡片重复堆叠 {course_count} 次，应为 1 次")
        if course not in snap["continueMeta"]:
            failures.append("单课：eyebrow/meta 未展示课程名（仅一次）")
        if len(snap["cards"]) != 1:
            failures.append(f"单课：书架应 1 张卡片，实际 {len(snap['cards'])}")

        # Card body click: select only, must not enter the classroom.
        cdp.eval(session_id, "document.querySelector('.course-card')?.click()")
        time.sleep(0.4)
        selected = _snapshot(cdp, session_id)
        if selected["classroomOpen"]:
            failures.append("单课：点击卡片主体直接进入了课堂（应只选中）")
        if not selected["cards"][0]["selected"]:
            failures.append("单课：点击卡片主体后未出现选中高亮")

        shot = OUT_DIR / "p62-today-shelf.png"
        shot.write_bytes(cdp.screenshot(session_id))

        # Explicit open button enters the classroom.
        _click_card_open(cdp, session_id, 0)
        time.sleep(0.5)
        opened = _snapshot(cdp, session_id)
        if not opened["classroomOpen"]:
            failures.append("单课：点击「进入课堂」未切换到课堂视图")

        evidence = {
            "passed": not failures,
            "checks": {
                "leaf_title": snap["continueTitle"],
                "course_name_once": course_count == 1,
                "meta_has_course": course in snap["continueMeta"],
                "body_click_no_jump": not selected["classroomOpen"],
                "body_click_selects": selected["cards"][0]["selected"],
                "open_button_enters_classroom": opened["classroomOpen"],
            },
            "screenshot": str(shot),
            "text": snap["continueText"],
        }
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
        server.should_exit = True
    return failures, evidence


def scenario_many_courses() -> tuple[list[str], dict[str, Any]]:
    failures: list[str] = []
    _, server, base_url, settings = _start_api()
    courses = _seed_many(settings)
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    evidence: dict[str, Any] = {}
    try:
        cdp, session_id, proc = _open_browser(base_url)
        _wait_shelf(cdp, session_id, min_cards=PAGE_SIZE)
        snap = _snapshot(cdp, session_id)

        if snap["cardCount"] != PAGE_SIZE:
            failures.append(f"多课：默认应显示 {PAGE_SIZE} 张卡片，实际 {snap['cardCount']}")
        if f"展开全部 {len(courses)} 门" not in snap["expandText"]:
            failures.append(f"多课：缺少「展开全部 {len(courses)} 门」按钮，实际 {snap['expandText']!r}")

        # Pin the first course: it must move to the top and persist after reload.
        if not _click_card_action(cdp, session_id, 0, "置顶"):
            failures.append("多课：未找到「置顶」按钮")
        time.sleep(0.3)
        pinned_snap = _snapshot(cdp, session_id)
        first_card = pinned_snap["cards"][0] if pinned_snap["cards"] else {}
        if "取消置顶" not in first_card.get("actions", []):
            failures.append("多课：置顶后首卡操作未变为「取消置顶」")
        if first_card.get("title") != courses[PINNED_INDEX]["course"]:
            failures.append(f"多课：置顶课程未排到首位，首卡为 {first_card.get('title')!r}")

        # Reload: pinned state must survive via localStorage.
        cdp.reload(session_id)
        _wait_shelf(cdp, session_id, min_cards=PAGE_SIZE)
        reloaded = _snapshot(cdp, session_id)
        storage = _local_storage(cdp, session_id)
        if courses[PINNED_INDEX]["id"] not in storage.get("pinned", []):
            failures.append("多课：reload 后置顶未从 localStorage 恢复")
        if not reloaded["cards"] or "取消置顶" not in reloaded["cards"][0].get("actions", []):
            failures.append("多课：reload 后首卡不再是置顶课程")

        # Search by leaf title (unique topic on course 3: 并发协程).
        _set_search(cdp, session_id, "协程")
        time.sleep(0.3)
        search_snap = _snapshot(cdp, session_id)
        search_titles = [c["leaf"] for c in search_snap["cards"]]
        if search_snap["cardCount"] != 1 or "并发协程" not in search_titles:
            failures.append(f"多课：按节标题搜索「协程」应命中 1 门，实际 {search_titles}")
        _set_search(cdp, session_id, "")
        time.sleep(0.2)

        # Filter tabs: 进行中 / 已完成 / 已归档 counts. The default page size
        # caps rendered cards at 6, so filtered totals come from the expand label.
        _click_tab(cdp, session_id, "进行中")
        time.sleep(0.2)
        active_snap = _snapshot(cdp, session_id)
        expected_active = len(courses) - 1  # completed one excluded
        active_match = re.search(r"展开全部\s*(\d+)", active_snap["expandText"])
        active_total = int(active_match.group(1)) if active_match else active_snap["cardCount"]
        if active_total != expected_active:
            failures.append(f"多课：进行中应 {expected_active} 门，实际 {active_total}")

        _click_tab(cdp, session_id, "已完成")
        time.sleep(0.2)
        done_snap = _snapshot(cdp, session_id)
        if done_snap["cardCount"] != 1:
            failures.append(f"多课：已完成应 1 门，实际 {done_snap['cardCount']}")

        # Archive the last course: leaves 全部, appears in 已归档; unarchive restores.
        _click_tab(cdp, session_id, "全部")
        time.sleep(0.2)
        cdp.eval(session_id, "document.querySelector('.shelf-expand')?.click()")
        time.sleep(0.3)
        all_snap = _snapshot(cdp, session_id)
        archive_index = next(
            (index for index, card in enumerate(all_snap["cards"]) if card["title"] == courses[ARCHIVED_INDEX]["course"]),
            None,
        )
        if archive_index is None:
            failures.append("多课：未找到待归档课程")
        else:
            _click_card_action(cdp, session_id, archive_index, "归档")
            time.sleep(0.3)
            after_archive = _snapshot(cdp, session_id)
            archived_titles = [c["title"] for c in after_archive["cards"]]
            if courses[ARCHIVED_INDEX]["course"] in archived_titles:
                failures.append("多课：归档后课程仍出现在「全部」")
            _click_tab(cdp, session_id, "已归档")
            time.sleep(0.2)
            archived_snap = _snapshot(cdp, session_id)
            archived_again = [c["title"] for c in archived_snap["cards"]]
            if courses[ARCHIVED_INDEX]["course"] not in archived_again:
                failures.append("多课：归档课程未进入「已归档」")
            _click_card_action(cdp, session_id, 0, "取消归档")
            time.sleep(0.3)
            _click_tab(cdp, session_id, "全部")
            time.sleep(0.2)
            restored = _snapshot(cdp, session_id)
            restore_match = re.search(r"展开全部\s*(\d+)", restored["expandText"])
            restored_total = int(restore_match.group(1)) if restore_match else restored["cardCount"]
            restored_titles = [c["title"] for c in restored["cards"]]
            if restored_total != len(courses):
                failures.append(f"多课：取消归档后应恢复 {len(courses)} 门，实际 {restored_total}")

        # Confirm all courses are rendered after restore (expand state is on).
        _click_tab(cdp, session_id, "全部")
        time.sleep(0.2)
        expanded = _snapshot(cdp, session_id)
        if expanded["cardCount"] != len(courses):
            failures.append(f"多课：展开后应 {len(courses)} 门，实际 {expanded['cardCount']}")

        shot = OUT_DIR / "p62-shelf-many.png"
        shot.write_bytes(cdp.screenshot(session_id))
        evidence = {
            "passed": not failures,
            "checks": {
                "default_page_size": snap["cardCount"] == PAGE_SIZE,
                "expand_button": f"展开全部 {len(courses)} 门" in snap["expandText"],
                "pin_to_top": first_card.get("title") == courses[PINNED_INDEX]["course"],
                "pin_persists_reload": courses[PINNED_INDEX]["id"] in storage.get("pinned", []),
                "search_by_leaf": search_snap["cardCount"] == 1 and "并发协程" in search_titles,
                "active_count": active_total == expected_active,
                "completed_count": done_snap["cardCount"] == 1,
                "archive_hides_from_all": courses[ARCHIVED_INDEX]["course"] not in archived_titles,
                "archive_shows_in_tab": courses[ARCHIVED_INDEX]["course"] in archived_again,
                "unarchive_restores": restored_total == len(courses),
                "expand_shows_all": expanded["cardCount"] == len(courses),
            },
            "screenshot": str(shot),
            "shelf_state": storage,
        }
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
        server.should_exit = True
    return failures, evidence


def scenario_responsive() -> tuple[list[str], dict[str, Any]]:
    failures: list[str] = []
    _, server, base_url, settings = _start_api()
    _seed_many(settings)
    cdp: _Cdp | None = None
    proc: subprocess.Popen[Any] | None = None
    measures: dict[str, Any] = {}
    try:
        cdp, session_id, proc = _open_browser(base_url)
        _wait_shelf(cdp, session_id, min_cards=PAGE_SIZE)

        for width in (1440, 768, 390):
            cdp.resize(session_id, width, 900)
            time.sleep(0.3)
            measures[str(width)] = _measure_overflow(cdp, session_id)
            if measures[str(width)].get("overflow"):
                failures.append(f"响应式：宽度 {width} 出现横向溢出（scrollW={measures[str(width)].get('scrollW')}）")

        cdp.resize(session_id, 390, 844)
        time.sleep(0.3)
        shot = OUT_DIR / "p62-today-mobile.png"
        shot.write_bytes(cdp.screenshot(session_id))

        evidence = {
            "passed": not failures,
            "checks": {"no_overflow": {k: not v.get("overflow") for k, v in measures.items()}},
            "measures": measures,
            "screenshot": str(shot),
        }
    finally:
        if cdp is not None and proc is not None:
            _close_browser(cdp, proc)
        server.should_exit = True
    return failures, evidence


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _ensure_dist()

    scenarios: dict[str, Any] = {}
    failures: list[str] = []

    for name, runner in (
        ("empty_shelf", scenario_empty),
        ("one_course", scenario_one_course),
        ("many_courses", scenario_many_courses),
        ("responsive", scenario_responsive),
    ):
        scenario_failures, evidence = runner()
        scenarios[name] = evidence
        failures.extend(f"[{name}] {item}" for item in scenario_failures)

    report = {
        "run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "viewport": {"width": 1440, "height": 900},
        "web_dist": str(DIST_DIR),
        "page_size": PAGE_SIZE,
        "scenarios": scenarios,
        "failures": failures,
        "ok": not failures,
    }
    (OUT_DIR / "p62-today.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if failures:
        print("P6.2 自测失败：")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(json.dumps({"ok": True, "artifact_dir": str(OUT_DIR), "dist": str(DIST_DIR)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
