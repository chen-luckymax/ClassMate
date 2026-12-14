"""Local HTTP boundary for ClassMate.

Run it directly for a future web frontend::

    python -m classmate.api --port 8765

The player bridge uses the same server for two things Streamlit cannot do:
``POST /runs/<id>/playhead`` receives the real HTML5 ``currentTime``, and
``GET /media/<id>`` serves the downloaded video with Range support.

Everything is bound to 127.0.0.1. Non-media endpoints require a bearer token
stored in ``data/api.token``; the media URL is intentionally tokenless because a
``<video>`` element cannot attach custom headers. The media route only serves a
path already recorded in that run's ``timeline.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import parse_qs, quote, unquote, urlparse

from .config import Settings
from .service import ServiceError, TaskService
from .utils import atomic_write_text

API_VERSION = "1.0"
_SERVER: ThreadingHTTPServer | None = None
_SERVER_LOCK = threading.Lock()
# Loopback origins the Streamlit UI can legitimately claim. An arbitrary page on
# the internet is not one of them.
_CORS_HOSTS = {"127.0.0.1", "localhost", "::1"}


def api_token_path(settings: Settings) -> Path:
    return Path(settings.data_dir) / "api.token"


def load_api_token(settings: Settings) -> str:
    explicit = os.environ.get("CLASSMATE_API_TOKEN", "").strip()
    if explicit:
        return explicit
    path = api_token_path(settings)
    if path.exists():
        try:
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        except OSError:
            pass
    value = secrets.token_hex(24)
    atomic_write_text(path, value + "\n")
    return value


def media_signature(token: str, run_id: str) -> str:
    """Short HMAC over the run id.

    A `<video>` element cannot send a bearer header, so the media route stays
    header-free — but it no longer accepts any caller who guesses a run id. The
    UI appends the signature it can compute because it also holds the token.
    """
    return hmac.new(token.encode("utf-8"), run_id.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def media_url(settings: Settings, run_id: str, *, base: str | None = None) -> str:
    base = (base or f"http://{settings.api_host}:{settings.api_port}").rstrip("/")
    token = load_api_token(settings)
    return f"{base}/media/{quote(run_id, safe='')}?t={media_signature(token, run_id)}"


# Route tables instead of if-chains. Adding an endpoint is one row here plus one
# method below; the 401 / 404 / 500 handling stays in one place, and a missing
# action cannot fall through to a wrong branch.
GET_ROUTES: dict[tuple[str, str], str] = {
    ("health", ""): "_get_health",
    ("runs", ""): "_get_runs",
    ("run", ""): "_get_run_status",
    ("run", "note"): "_get_run_note",
    ("run", "timeline"): "_get_run_timeline",
    ("run", "playhead"): "_get_run_playhead",
    ("practice", "history"): "_get_practice_history",
}

POST_ROUTES: dict[tuple[str, str], str] = {
    ("runs", ""): "_post_runs",
    ("run", "explain"): "_post_run_explain",
    ("run", "playhead"): "_post_run_playhead",
    ("run", "cancel"): "_post_run_cancel",
    ("practice", "submit"): "_post_practice_submit",
}


class _Handler(BaseHTTPRequestHandler):
    server_version = f"ClassMateAPI/{API_VERSION}"
    protocol_version = "HTTP/1.1"
    service: TaskService
    token: str

    def log_message(self, _format: str, *args: Any) -> None:
        return

    def _cors(self) -> None:
        # Echo only loopback origins. The old wildcard let any page on the
        # internet read local responses with fetch(), which is not needed for
        # Streamlit and was never intended.
        origin = (self.headers.get("Origin") or "").strip()
        if origin and (urlparse(origin).hostname or "") in _CORS_HOSTS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-ClassMate-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorized(self) -> bool:
        # Constant-time: a local process can otherwise recover the token byte by
        # byte from response timings.
        return hmac.compare_digest(self.headers.get("X-ClassMate-Token", ""), self.token)

    def _query(self, name: str) -> str:
        values = parse_qs(urlparse(self.path).query).get(name) or [""]
        return values[0]

    def _payload(self) -> dict[str, Any]:
        try:
            size = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            size = 0
        if size <= 0 or size > 4 * 1024 * 1024:
            return {}
        data = self.rfile.read(size)
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _route(self) -> tuple[str, str, str]:
        path = unquote(urlparse(self.path).path).rstrip("/") or "/"
        if path == "/runs":
            return "runs", "", ""
        match = re.fullmatch(r"/runs/([^/]+)(?:/(.*))?", path)
        if match:
            return "run", match.group(1), (match.group(2) or "").rstrip("/")
        match = re.fullmatch(r"/media/([^/]+)", path)
        if match:
            return "media", match.group(1), ""
        match = re.fullmatch(r"/practice(?:/([^/]+))?", path)
        if match:
            return "practice", "", (match.group(1) or "").rstrip("/")
        return path.strip("/"), "", ""

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        kind, run_id, action = self._route()
        if kind == "media":
            # A video element cannot send X-ClassMate-Token, so this route
            # relies on the per-run signature instead of staying wide open.
            self._serve_media(run_id, self._query("t"))
            return
        if not self._authorized():
            self._send_json(401, {"ok": False, "error": "bad token"})
            return
        handler = GET_ROUTES.get((kind, action))
        if handler is None:
            self._send_json(404, {"ok": False, "error": self._not_found(kind)})
            return
        self._dispatch(handler, run_id)

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send_json(401, {"ok": False, "error": "bad token"})
            return
        kind, run_id, action = self._route()
        handler = POST_ROUTES.get((kind, action))
        if handler is None:
            self._send_json(404, {"ok": False, "error": self._not_found(kind)})
            return
        self._dispatch(handler, run_id, self._payload())

    def _not_found(self, kind: str) -> str:
        return "unknown run endpoint" if kind == "run" else "not found"

    def _dispatch(self, handler: str, run_id: str, payload: dict[str, Any] | None = None) -> None:
        try:
            getattr(self, handler)(run_id, payload or {})
        except ServiceError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # -- GET handlers: read, then send. No branching on the path. ----------

    def _get_health(self, _run_id: str, _payload: dict[str, Any]) -> None:
        self._send_json(200, self.service.health())

    def _get_runs(self, _run_id: str, _payload: dict[str, Any]) -> None:
        self._send_json(200, {"ok": True, "runs": self.service.list_runs()})

    def _get_run_status(self, run_id: str, _payload: dict[str, Any]) -> None:
        self._send_json(200, {"ok": True, **self.service.get_status(run_id)})

    def _get_run_note(self, run_id: str, _payload: dict[str, Any]) -> None:
        self._send_json(200, self.service.get_note(run_id))

    def _get_run_timeline(self, run_id: str, _payload: dict[str, Any]) -> None:
        self._send_json(
            200,
            {"ok": True, "run_id": run_id, "timeline": self.service.get_timeline(run_id)},
        )

    def _get_run_playhead(self, run_id: str, _payload: dict[str, Any]) -> None:
        self._send_json(200, {"ok": True, "run_id": run_id, **self.service.get_playhead(run_id)})

    def _get_practice_history(self, _run_id: str, _payload: dict[str, Any]) -> None:
        exercise_key = self._query("exercise_key")
        submissions = self.service.exercise_history(exercise_key)
        self._send_json(200, {"ok": True, "exercise_key": exercise_key, "submissions": submissions})

    # -- POST handlers -----------------------------------------------------

    def _post_runs(self, _run_id: str, payload: dict[str, Any]) -> None:
        result = self.service.start_run(
            str(payload.get("source") or ""),
            subtitle=str(payload.get("subtitle") or "") or None,
            cookies=str(payload.get("cookies") or "") or None,
            cookies_from_browser=str(payload.get("cookies_from_browser") or "") or None,
            run_id=str(payload.get("run_id") or "") or None,
            background=bool(payload.get("background", True)),
            quick=payload.get("quick") if isinstance(payload.get("quick"), dict) else None,
            scenario=str(payload.get("scenario") or "") or None,
            progress=None,
        )
        self._send_json(200, result)

    def _post_run_explain(self, run_id: str, payload: dict[str, Any]) -> None:
        result = self.service.explain_segment(
            run_id,
            float(payload.get("t") or 0.0),
            question=str(payload.get("question") or ""),
            video_title=str(payload.get("video_title") or ""),
        )
        self._send_json(200, result)

    def _post_run_playhead(self, run_id: str, payload: dict[str, Any]) -> None:
        result = self.service.set_playhead(
            run_id,
            float(payload.get("t") or 0.0),
            source=str(payload.get("source") or "player"),
            playing=bool(payload.get("playing", False)),
        )
        self._send_json(200, result)

    def _post_run_cancel(self, run_id: str, _payload: dict[str, Any]) -> None:
        self._send_json(200, self.service.cancel(run_id))

    def _post_practice_submit(self, _run_id: str, payload: dict[str, Any]) -> None:
        self._send_json(200, self.service.submit_exercise(payload))

    def do_PUT(self) -> None:  # noqa: N802
        # PUT is only an alias on resource-shaped endpoints. It used to alias
        # do_POST wholesale, so `PUT /runs` started a real download job.
        kind, _run_id, action = self._route()
        if kind == "run" and action == "playhead":
            self.do_POST()
            return
        self._send_json(405, {"ok": False, "error": "method not allowed"})

    def do_HEAD(self) -> None:  # noqa: N802
        # Browsers sometimes probe media with HEAD before a Range request.
        kind, run_id, _action = self._route()
        if kind != "media":
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self._cors()
            self.end_headers()
            return
        if not hmac.compare_digest(self._query("t"), media_signature(self.token, run_id)):
            self._send_json(403, {"ok": False, "error": "bad media signature"})
            return
        try:
            path = self.service.get_video_path(run_id)
        except Exception:
            path = None
        if path is None:
            self._send_json(404, {"ok": False, "error": "video not found"})
            return
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self._cors()
        self.end_headers()

    # -- media ---------------------------------------------------------

    def _serve_media(self, run_id: str, signature: str = "") -> None:
        if not hmac.compare_digest(signature, media_signature(self.token, run_id)):
            self._send_json(403, {"ok": False, "error": "bad media signature"})
            return
        try:
            path = self.service.get_video_path(run_id)
        except Exception:
            path = None
        if path is None:
            self._send_json(404, {"ok": False, "error": "video not found"})
            return
        try:
            size = path.stat().st_size
            start = 0
            end = size - 1
            status = 200
            range_header = (self.headers.get("Range") or "").strip()
            if range_header:
                # A malformed Range must be answered 400 before any header goes
                # out. It used to fall into the generic handler, which tried to
                # send a 500 after 206 headers were already on the wire.
                if not range_header.startswith("bytes="):
                    self._send_json(400, {"ok": False, "error": "bad Range header"})
                    return
                raw = range_header[len("bytes=") :].split(",", 1)[0]
                left, _, right = raw.partition("-")
                try:
                    if left.strip():
                        start = max(0, int(left))
                        if right.strip():
                            end = min(size - 1, int(right))
                    elif right.strip():
                        # suffix range: last N bytes
                        start = max(0, size - int(right))
                    else:
                        raise ValueError("empty range")
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "bad Range header"})
                    return
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self._cors()
                    self.end_headers()
                    return
                status = 206
                self.send_response(status)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(status)
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            length = end - start + 1
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-cache")
            self._cors()
            self.end_headers()
            with path.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            try:
                self._send_json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            except Exception:
                pass


def ensure_server(settings: Settings, service: TaskService | None = None) -> str:
    """Start the API in a daemon thread for the Streamlit player bridge.

    Returns the base URL, or an empty string if the port is occupied by a
    different instance. A caller that cannot start it should fall back to
    Streamlit's built-in ``st.video`` instead of pretending the playhead works.
    """
    global _SERVER
    with _SERVER_LOCK:
        if _SERVER is not None:
            return f"http://{settings.api_host}:{settings.api_port}"
        token = load_api_token(settings)
        base = f"http://{settings.api_host}:{settings.api_port}"
        svc = service or TaskService(settings)
        handler = type("BoundAPIHandler", (_Handler,), {"service": svc, "token": token})
        try:
            httpd = ThreadingHTTPServer((settings.api_host, int(settings.api_port)), handler)
        except OSError:
            # A separately launched `python -m classmate.api` is a valid
            # owner of the port. Reuse it only if its health response belongs
            # to this data directory.
            try:
                req = urlrequest.Request(base + "/health", headers={"X-ClassMate-Token": token})
                with urlrequest.urlopen(req, timeout=1.5) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if Path(str(payload.get("data_dir") or "")).resolve() == Path(settings.data_dir).resolve():
                    return base
            except (urlerror.URLError, OSError, ValueError, json.JSONDecodeError):
                pass
            return ""
        httpd.daemon_threads = True
        thread = threading.Thread(target=httpd.serve_forever, name="classmate-api", daemon=True)
        thread.start()
        _SERVER = httpd
        return base


def serve(settings: Settings, *, host: str | None = None, port: int | None = None) -> int:
    service = TaskService(settings)
    handler = type(
        "BoundAPIHandler",
        (_Handler,),
        {"service": service, "token": load_api_token(settings)},
    )
    httpd = ThreadingHTTPServer((host or settings.api_host, int(port or settings.api_port)), handler)
    httpd.daemon_threads = True
    print(f"[api] listening on http://{httpd.server_address[0]}:{httpd.server_address[1]}", flush=True)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClassMate local HTTP API")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    return serve(settings, host=args.host, port=args.port)


if __name__ == "__main__":
    raise SystemExit(main())
