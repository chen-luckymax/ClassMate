"""Real-browser end-to-end check for the ClassMate presence extension.

What it does (everything lives in throwaway temp dirs; production ``data/`` and
the production extension manifest are untouched):

1. Starts a throwaway FastAPI per browser on its own temp port with a temp
   ``data_dir`` and a temp token, seeded with one run whose ``source_url``
   matches the local test video page.
2. Generates a real playable mp4 (ffmpeg/libx264) and serves local pages from a
   local static server: a matched video page, a non-video (text) page, an SPA
   page that injects a video after a hash route, and an unknown video page.
3. Copies the extension to a temp dir and adds a test-only content-script match
   for the local page (production manifest is not modified).
4. Launches Chrome (for Testing / installed) and Edge with the unpacked
   extension, saves baseUrl + token, then verifies:
   - matched run: real ``currentTime`` advances, ``source=player`` / ``fresh``,
     meta reports "正在跟播"; pause only updates, does not claim following;
     close page and wait past the 20s TTL -> ``fresh=false``.
   - non-video page: a ``has_video=false`` frame is reported (not silently skipped).
   - SPA switch: after the route change a ``has_video=true`` frame is reported.
   - unknown video: watching snapshot written, no course created, no run
     ``ui_state``; a no-run controller can answer "你正在看《标题》…".
5. Real bilibili / YouTube pages are probed best effort; autoplay / login /
   network failures are recorded honestly and never turned into a fake pass.

Run from the repo root with the project venv:

    .venv/Scripts/python.exe scripts/presence_extension_check.py [--browser both|chrome|edge]

Evidence: ``artifacts/self-check/latest/presence-extension-real.json``;
screenshot: ``artifacts/self-check/latest/presence-extension.png`` and
``presence-extension-options.png``.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"

# Per-browser offsets keep every API / static / debug port independent.
_BASE_API_PORT = 8797
_BASE_WEB_PORT = 8798
_BASE_DEBUG_PORT = 9233

_BROWSER_EXES: dict[str, list[Path]] = {
    "chrome": [
        Path(r"C:\Users\陈懒人\AppData\Local\ms-playwright\chromium-1255\chrome-win64\chrome.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ],
    "edge": [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ],
}

REAL_SITE_PROBES = [
    ("bilibili", "https://www.bilibili.com/video/BV14Cetz4E43"),
    ("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
]


def _exe_version(exe: Path) -> str:
    # Edge on Windows prints nothing to stdout for --version; fall back to the
    # PE version resource read through PowerShell.
    try:
        proc = subprocess.run(
            [str(exe), "--version"], capture_output=True, text=True, timeout=10
        )
        version = (proc.stdout or proc.stderr or "").strip()
        if version:
            return version
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Item -LiteralPath '{exe}').VersionInfo.ProductVersion"],
            capture_output=True, text=True, timeout=10,
        )
        return (proc.stdout or "").strip() or "unknown"
    except Exception:
        return "unknown"


def _pick_browsers(choice: str) -> list[tuple[str, Path, str]]:
    wanted = ["chrome", "edge"] if choice == "both" else [choice]
    out: list[tuple[str, Path, str]] = []
    for name in wanted:
        for exe in _BROWSER_EXES[name]:
            if exe.is_file():
                out.append((name, exe, _exe_version(exe)))
                break
    if not out:
        raise SystemExit("未找到可用的 Chrome / Edge / Chromium 浏览器")
    return out


def _seed_run(settings: Any, page_url: str, run_id: str, title: str) -> None:
    folder = Path(settings.data_dir) / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps(
            {
                "title": title,
                "source_url": page_url,
                "duration": 12.0,
                "sections": [{"id": "s1", "start": 0, "end": 12, "title": "本地联调片段"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n本地联调片段。\n", encoding="utf-8")


def _generate_video(ffmpeg: str, video_path: Path) -> None:
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24:duration=12",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
        "-c:a", "aac", "-movflags", "+faststart", str(video_path),
    ]
    subprocess.run(cmd, check=True, timeout=60)


def _video_page_html(video_name: str, title: str, with_video: bool) -> str:
    video = (
        f'<video id="v" muted controls autoplay playsinline src="{video_name}"></video>'
        if with_video
        else '<p id="status">本页没有 video（图文 / 主页 / 搜索页）</p>'
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
  <head><meta charset="utf-8" /><title>{title}</title></head>
  <body>
    <h1>{title}</h1>
    {video}
    <p id="status">status</p>
    <script>
      const v = document.getElementById('v');
      const status = document.getElementById('status');
      function tick() {{
        if (!v) {{ status.textContent = 'no video'; return; }}
        status.textContent = `currentTime=${{v.currentTime.toFixed(2)}} paused=${{v.paused}} ended=${{v.ended}}`;
      }}
      if (v) {{ v.addEventListener('timeupdate', tick); v.addEventListener('play', tick);
        v.addEventListener('pause', tick); }}
    </script>
  </body>
</html>
"""


def _spa_page_html(video_name: str, title: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
  <head><meta charset="utf-8" /><title>{title}</title></head>
  <body>
    <h1 id="route">home</h1>
    <button id="enter">进入视频页</button>
    <div id="mount"></div>
    <script>
      const mount = document.getElementById('mount');
      document.getElementById('enter').addEventListener('click', () => {{
        location.hash = '#/video';
        const v = document.createElement('video');
        v.id = 'spa-video';
        v.muted = true; v.controls = true; v.autoplay = true; v.src = '{video_name}';
        mount.appendChild(v);
        document.getElementById('route').textContent = 'video';
      }});
    </script>
  </body>
</html>
"""


def _copy_extension(src_dir: Path, dst_dir: Path, web_port: int) -> None:
    shutil.copytree(src_dir, dst_dir, dirs_exist_ok=True)
    manifest_path = dst_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    match = f"http://127.0.0.1:{web_port}/*"
    matches = manifest["content_scripts"][0].setdefault("matches", [])
    if match not in matches:
        matches.append(match)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def _start_static_server(web_dir: Path, port: int) -> ThreadingHTTPServer:
    class _Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(web_dir), **kwargs)

        def log_message(self, *_args: Any) -> None:
            return

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except (ConnectionResetError, BrokenPipeError):
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _start_api(settings: Any, token: str, port: int):
    import uvicorn

    from classmate.api_fast.app import create_app
    from classmate.core import Database

    db = Database(Path(settings.data_dir) / "classmate.db")
    app = create_app(settings, db, token=token, auto_import=False)
    hits: list[dict[str, Any]] = []

    @app.middleware("http")
    async def _presence_recorder(request, call_next):
        if request.method == "POST" and request.url.path == "/api/v1/presence":
            try:
                body = await request.body()
                hits.append({"at": time.time(), "body": json.loads(body or b"{}")})
            except Exception:
                hits.append({"at": time.time(), "body": None})
        return await call_next(request)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="on", log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    return app, server, hits


class Cdp:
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

    def close_target(self, target_id: str) -> None:
        self._call("Target.closeTarget", {"targetId": target_id})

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


def _http_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


OUR_EXTENSION_NAME = "ClassMate 跟播上报"


def _discover_extension(cdp: Cdp, debug_port: int) -> str:
    """Return our extension ID, polling the SW target until the extension loads."""
    deadline = time.monotonic() + 20.0
    last_error = "未发现我们的扩展后台目标（扩展可能未加载）"
    while time.monotonic() < deadline:
        targets = _http_json(f"http://127.0.0.1:{debug_port}/json/list")
        for target in targets:
            if target.get("type") not in {"service_worker", "background_page"}:
                continue
            target_id = target["id"]
            attached = cdp._call("Target.attachToTarget", {"targetId": target_id, "flatten": True})
            session_id = attached["sessionId"]
            try:
                name = cdp.eval(session_id, "chrome.runtime.getManifest().name", await_promise=False)
                if name == OUR_EXTENSION_NAME:
                    return target["url"].split("/")[2]
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            finally:
                cdp._call("Target.detachFromTarget", {"targetId": target_id})
        time.sleep(0.5)
    raise RuntimeError(last_error)


def _attach_sw_logger(debug_port: int, extension_id: str, evidence: dict[str, Any]) -> None:
    """Best-effort capture of background service-worker console / exceptions."""
    from websockets.sync.client import connect

    targets = _http_json(f"http://127.0.0.1:{debug_port}/json/list")
    sw = next(
        (t for t in targets if extension_id in t.get("url", "") and t.get("type") == "service_worker"),
        None,
    )
    if not sw:
        evidence["steps"]["sw_log"] = ["no service worker target"]
        return
    ws = connect(sw["webSocketDebuggerUrl"], max_size=8 * 1024 * 1024, legacy=True)
    ws.send(json.dumps({"id": 1, "method": "Runtime.enable"}))
    logs: list[Any] = []

    def pump() -> None:
        while True:
            try:
                msg = json.loads(ws.recv())
            except Exception:
                break
            if msg.get("method") in {"Runtime.consoleAPICalled", "Runtime.exceptionThrown"}:
                logs.append(msg)

    threading.Thread(target=pump, daemon=True).start()
    evidence["steps"]["sw_log"] = logs


def _save_extension_options(cdp: Cdp, extension_id: str, token: str, api_port: int, evidence: dict[str, Any]) -> None:
    options_url = f"chrome-extension://{extension_id}/options.html"
    opt_target, opt_session = cdp.open_target(options_url)
    cdp._call("Page.enable", session_id=opt_session)
    time.sleep(0.8)
    cdp.eval(
        opt_session,
        f"""
        (() => {{
          document.getElementById('baseUrl').value = 'http://127.0.0.1:{api_port}';
          document.getElementById('token').value = {json.dumps(token)};
          document.getElementById('save').click();
          return 'saved';
        }})()
        """,
    )
    time.sleep(0.6)
    stored = cdp.eval(
        opt_session,
        "chrome.storage.local.get(['baseUrl','token']).then(v => JSON.stringify(v))",
    )
    stored_obj = json.loads(stored) if stored else {}
    if "token" in stored_obj:
        stored_obj["token"] = "***"
    evidence["steps"]["options"] = {"saved": True, "stored": stored_obj}
    (OUT_DIR / "presence-extension-options.png").write_bytes(cdp.screenshot(opt_session))
    cdp.close_target(opt_target)


def _collect_playing(cdp: Cdp, video_session: str, controller: Any, settings: Any, read_ui_t: Any, run_id: str) -> list[dict[str, Any]]:
    cdp.eval(video_session, "const v=document.getElementById('v'); v.muted=true; v.play(); 'playing'")
    samples: list[dict[str, Any]] = []
    deadline = time.monotonic() + 9.0
    while time.monotonic() < deadline:
        time.sleep(1.0)
        cdp.eval(video_session, "const v=document.getElementById('v'); if(v.paused) v.play(); 'tick'")
        controller._refresh_playhead()
        ui = read_ui_t(settings, run_id)
        page_state = cdp.eval(
            video_session,
            "JSON.stringify({t: document.getElementById('v').currentTime, paused: document.getElementById('v').paused})",
        )
        samples.append(
            {
                "elapsed_s": round(9.0 - (deadline - time.monotonic()), 2),
                "page": json.loads(page_state),
                "ui": ui,
                "controller_live": bool(controller._live),
            }
        )
    return samples


def _norm_url(url: str) -> str:
    base = str(url or "").split("#", 1)[0].split("?", 1)[0]
    return base.rstrip("/").lower()


def _last_hit(hits: list[dict[str, Any]], url: str) -> dict[str, Any] | None:
    target = _norm_url(url)
    for hit in reversed(hits):
        body = hit.get("body") or {}
        if _norm_url(body.get("url") or "") == target:
            return body
    return None


def _verify_matched_flow(
    cdp: Cdp, controller: Any, settings: Any, read_ui_t: Any, run_id: str,
    page_url: str, hits: list[dict[str, Any]], evidence: dict[str, Any],
) -> None:
    video_target, video_session = cdp.open_target(page_url)
    cdp._call("Page.enable", session_id=video_session)
    cdp._call("Runtime.enable", session_id=video_session)
    play_samples = _collect_playing(cdp, video_session, controller, settings, read_ui_t, run_id)
    live_context = controller.context_payload()
    for sample in reversed(play_samples):
        if sample["controller_live"]:
            live_context = controller.context_payload()
            break
    diag = cdp.eval(video_session, "JSON.stringify(window.__classmate_presence ?? null)")
    last_play = play_samples[-1]

    cdp.eval(video_session, "document.getElementById('v').pause(); 'paused'")
    time.sleep(4.0)
    controller._refresh_playhead()
    ui_paused = read_ui_t(settings, run_id)

    cdp.close_target(video_target)
    time.sleep(23.0)
    controller._refresh_playhead()
    ui_ttl = read_ui_t(settings, run_id)

    live_sample = next((s for s in reversed(play_samples) if s["controller_live"]), None)
    evidence["steps"]["matched"] = {
        "presence_hits": len(hits),
        "hit_bodies": [h["body"] for h in hits],
        "diag": json.loads(diag) if diag else None,
        "samples": play_samples,
        "controller_live": bool(live_sample and live_sample["controller_live"]),
        "meta": live_context.get("meta", ""),
        "ui_state": (live_sample or last_play)["ui"],
        "paused": {"ui_state": ui_paused, "controller_live": bool(controller._live)},
        "ttl": {"ui_state": ui_ttl, "controller_live": bool(controller._live)},
    }

    shot_target, shot_session = cdp.open_target(page_url)
    cdp._call("Page.enable", session_id=shot_session)
    time.sleep(1.0)
    (OUT_DIR / "presence-extension.png").write_bytes(cdp.screenshot(shot_session))
    cdp.close_target(shot_target)

    play_body = hits[-1]["body"] or {} if hits else {}
    assert len(hits) >= 1, "播放期间没有收到任何 presence 上报"
    assert float(play_body.get("current_time", -1)) >= 0
    assert live_sample is not None, "播放期间没有进入跟播状态"
    assert live_sample["ui"]["source"] == "player"
    assert live_sample["ui"]["playing"] is True
    assert "正在跟播" in evidence["steps"]["matched"]["meta"]
    assert ui_paused["playing"] is False
    assert controller._live is False
    assert ui_ttl["fresh"] is False
    assert controller._live is False


def _verify_non_video(cdp: Cdp, page_url: str, hits: list[dict[str, Any]], evidence: dict[str, Any]) -> None:
    target, session = cdp.open_target(page_url)
    cdp._call("Page.enable", session_id=session)
    time.sleep(2.0)
    diag = cdp.eval(session, "JSON.stringify(window.__classmate_presence ?? null)")
    body = _last_hit(hits, page_url)
    evidence["steps"]["non_video"] = {"diag": json.loads(diag) if diag else None, "last_hit": body}
    assert body is not None, "非视频页没有上报 presence"
    assert body.get("has_video") is False, "非视频页不应上报 has_video=true"
    cdp.close_target(target)


def _verify_spa(cdp: Cdp, page_url: str, hits: list[dict[str, Any]], evidence: dict[str, Any]) -> None:
    target, session = cdp.open_target(page_url)
    cdp._call("Page.enable", session_id=session)
    time.sleep(1.5)
    before = _last_hit(hits, page_url)
    cdp.eval(session, "document.getElementById('enter').click(); 'entered'")
    time.sleep(2.0)
    page_state = cdp.eval(
        session,
        """
        JSON.stringify({
          route: document.getElementById('route').textContent,
          videos: document.querySelectorAll('video').length,
          presence: document.body.dataset.presence || null,
          rect: (function(){var v=document.querySelector('video'); if(!v) return null; var r=v.getBoundingClientRect(); return {w:r.width, h:r.height, t:v.currentTime, paused:v.paused};})()
        })
        """,
    )
    diag = cdp.eval(session, "JSON.stringify(window.__classmate_presence ?? null)")
    after = _last_hit(hits, page_url)
    evidence["steps"]["spa"] = {
        "before": before, "after": after,
        "page": json.loads(page_state) if page_state else None,
        "diag": json.loads(diag) if diag else None,
    }
    assert after is not None, "SPA 切换后没有上报 presence"
    assert after.get("has_video") is True, "SPA 进入视频页后应上报 has_video=true"
    assert float(after.get("current_time", -1)) >= 0
    cdp.close_target(target)


def _verify_unknown_video(
    cdp: Cdp, settings: Any, meta_controller: Any, hits: list[dict[str, Any]],
    evidence: dict[str, Any], page_url: str, title: str, run_id: str,
) -> None:
    from classmate.desktop_runs import read_watching

    target, session = cdp.open_target(page_url)
    cdp._call("Page.enable", session_id=session)
    time.sleep(3.0)
    page_state = cdp.eval(
        session,
        """
        JSON.stringify({
          videos: document.querySelectorAll('video').length,
          presence: document.body.dataset.presence || null,
          rect: (function(){var v=document.querySelector('video'); if(!v) return null; var r=v.getBoundingClientRect(); return {w:r.width, h:r.height, t:v.currentTime, paused:v.paused};})()
        })
        """,
    )
    watching = read_watching(settings)
    videos_dir = Path(settings.data_dir) / "videos"
    run_dirs = sorted(p.name for p in videos_dir.iterdir() if p.is_dir())
    meta_controller.ask("我在看什么")
    answer = meta_controller._chat("")[-1]["content"]
    evidence["steps"]["unknown_video"] = {
        "page": json.loads(page_state) if page_state else None,
        "watching": watching,
        "run_dirs": run_dirs,
        "meta": answer,
    }
    assert watching["url"].split("#", 1)[0] == page_url, "陌生视频应写入 watching"
    assert watching["has_video"] is True
    assert title in answer, "无 run 控制器应能回答正在看的视频标题"
    assert run_dirs == [run_id], "陌生视频不应创建新课程记录"
    cdp.close_target(target)


def _probe_real_sites(cdp: Cdp, hits: list[dict[str, Any]], evidence: dict[str, Any]) -> None:
    probes: list[dict[str, Any]] = []
    covered = False
    play_all_videos = (
        "Array.from(document.querySelectorAll('video')).forEach(function(v){"
        "v.muted=true;var p=v.play();if(p&&p.catch){p.catch(function(){});}});"
    )
    for site, url in REAL_SITE_PROBES:
        try:
            target, session = cdp.open_target(url)
            cdp._call("Page.enable", session_id=session)
            time.sleep(4.0)
            # 自动播放常被浏览器策略拦住；静音后再 play()，给播放器一个合规起点。
            cdp.eval(session, play_all_videos)
            time.sleep(4.0)
            body = _last_hit(hits, url)
            final_url = cdp.eval(session, "location.href")
            probe = {"site": site, "url": url, "final_url": final_url, "last_hit": body}
            if body and body.get("has_video") is True and (body.get("playing") or body.get("current_time", 0) > 0):
                covered = True
            probes.append(probe)
            cdp.close_target(target)
        except Exception as exc:
            probes.append({"site": site, "url": url, "error": f"{type(exc).__name__}: {exc}"})
    evidence["real_sites"] = {"covered": covered, "probes": probes}


def _run_browser(
    index: int, name: str, exe: Path, version: str, shared_video: Path,
    evidence_root: dict[str, Any], first: bool,
) -> dict[str, Any]:
    from classmate.config import Settings
    from classmate.desktop_runs import read_ui_t
    from classmate.pet_controller import PetController

    api_port = _BASE_API_PORT + index * 10
    web_port = _BASE_WEB_PORT + index * 10
    # 随机调试端口，避免上一轮残留浏览器进程占住固定端口导致新实例扩展挂不上。
    debug_port = 19000 + index * 100 + random.randint(0, 99)

    bucket: dict[str, Any] = {
        "name": name, "exe": str(exe), "version": version,
        "ports": {"api": api_port, "web": web_port, "debug": debug_port},
        "steps": {}, "ok": False,
    }
    evidence_root["browsers"].append(bucket)

    scratch = tempfile.TemporaryDirectory(prefix="classmate_presence_e2e_")
    scratch_path = Path(scratch.name)
    web_dir = scratch_path / "web"
    ext_dir = scratch_path / "ext"
    profile_dir = scratch_path / "profile"
    web_dir.mkdir(parents=True)

    controller = None
    meta_controller = None
    api_server = None
    static_server = None
    cdp: Cdp | None = None
    proc = None
    try:
        settings = Settings(root=ROOT, data_dir=scratch_path / "data")
        run_id = "presence_demo"
        video_name = shared_video.name
        shutil.copy(shared_video, web_dir / video_name)
        matched_url = f"http://127.0.0.1:{web_port}/matched-video.html"
        unknown_url = f"http://127.0.0.1:{web_port}/unknown-video.html"
        non_video_url = f"http://127.0.0.1:{web_port}/non-video.html"
        spa_url = f"http://127.0.0.1:{web_port}/spa.html"

        _seed_run(settings, matched_url, run_id, "跟播联调课")
        (web_dir / "matched-video.html").write_text(_video_page_html(video_name, "Presence 联调视频页", True), encoding="utf-8")
        (web_dir / "unknown-video.html").write_text(_video_page_html(video_name, "陌生联调视频", True), encoding="utf-8")
        (web_dir / "non-video.html").write_text(_video_page_html(video_name, "图文联调页", False), encoding="utf-8")
        (web_dir / "spa.html").write_text(_spa_page_html(video_name, "SPA 联调页"), encoding="utf-8")

        _copy_extension(ROOT / "extensions" / "classmate-presence", ext_dir, web_port)
        static_server = _start_static_server(web_dir, web_port)

        import secrets
        token = secrets.token_hex(24)
        _app, api_server, hits = _start_api(settings, token, api_port)

        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication(["classmate-presence-check"])
        controller = PetController(settings, hotkey_spec="")
        run = next(r for r in controller.runs() if r["run_id"] == run_id)
        controller._select_run(run, source="auto")
        meta_controller = PetController(settings, hotkey_spec="")

        args = [
            str(exe), f"--remote-debugging-port={debug_port}", f"--user-data-dir={profile_dir}",
            f"--disable-extensions-except={ext_dir}", f"--load-extension={ext_dir}",
            "--no-first-run", "--no-default-browser-check", "--disable-sync", "about:blank",
        ]
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3.0)
        version_info = _http_json(f"http://127.0.0.1:{debug_port}/json/version")
        cdp = Cdp(version_info["webSocketDebuggerUrl"])
        extension_id = _discover_extension(cdp, debug_port)
        bucket["extension_id"] = extension_id
        _attach_sw_logger(debug_port, extension_id, bucket)

        _save_extension_options(cdp, extension_id, token, api_port, bucket)
        _verify_matched_flow(cdp, controller, settings, read_ui_t, run_id, matched_url, hits, bucket)
        _verify_non_video(cdp, non_video_url, hits, bucket)
        _verify_spa(cdp, spa_url, hits, bucket)
        _verify_unknown_video(cdp, settings, meta_controller, hits, bucket, unknown_url, "陌生联调视频", run_id)
        _probe_real_sites(cdp, hits, bucket)
        bucket["hits"] = [h["body"] for h in hits]
        bucket["ok"] = True
    except AssertionError as exc:
        bucket["ok"] = False
        bucket["error"] = f"断言未通过：{exc}"
        raise
    except Exception as exc:
        bucket["ok"] = False
        bucket["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        try:
            if cdp is not None:
                cdp.close()
        except Exception:
            pass
        try:
            if api_server is not None:
                api_server.should_exit = True
        except Exception:
            pass
        try:
            if static_server is not None:
                static_server.shutdown()
        except Exception:
            pass
        try:
            if proc is not None:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    check=False, capture_output=True,
                )
                proc.wait(timeout=8)
        except Exception:
            pass
        try:
            scratch.cleanup()
        except Exception:
            # 浏览器退出后个别缓存句柄仍被占用，临时目录稍后由系统回收。
            pass
    return bucket


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser(description="ClassMate presence extension real-browser check")
    parser.add_argument("--browser", choices=["both", "chrome", "edge"], default="both")
    args = parser.parse_args()

    from classmate.config import Settings  # noqa: F401  (ensure settings importable early)
    import imageio_ffmpeg

    scratch_shared = tempfile.TemporaryDirectory(prefix="classmate_presence_video_")
    shared_video = Path(scratch_shared.name) / "demo.mp4"
    _generate_video(imageio_ffmpeg.get_ffmpeg_exe(), shared_video)

    evidence: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "browsers": [],
        "real_sites": {"covered": False, "probes": []},
        "ok": False,
    }
    browsers = _pick_browsers(args.browser)
    failures = 0
    for index, (name, exe, version) in enumerate(browsers):
        try:
            _run_browser(index, name, exe, version, shared_video, evidence, first=index == 0)
        except Exception:
            failures += 1

    evidence["ok"] = failures == 0
    real_covered = any(b.get("real_sites", {}).get("covered") for b in evidence["browsers"])
    evidence["real_sites"] = {
        "covered": real_covered,
        "probes": [p for b in evidence["browsers"] for p in b.get("real_sites", {}).get("probes", [])],
    }
    try:
        (OUT_DIR / "presence-extension-real.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    scratch_shared.cleanup()

    print(
        "PRESENCE_EXTENSION_OK" if evidence["ok"] else "PRESENCE_EXTENSION_FAILED",
        json.dumps(
            {
                "browsers": [{"name": b["name"], "version": b["version"], "ok": b["ok"]} for b in evidence["browsers"]],
                "real_site_covered": real_covered,
            },
            ensure_ascii=False,
        ),
    )
    return 0 if evidence["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
