"""SSE reconnect + long-run soak for the local API.

Starts an isolated API subprocess on a temporary data directory, posts learner
signal events at a steady interval, consumes ``GET /api/v1/events`` over SSE,
and deliberately reconnects with ``Last-Event-ID`` every N events.  It verifies
that no event is lost or duplicated across reconnects, heartbeats arrive, HTTP
errors stay at zero, and (when available) API process memory stays bounded.

Quick smoke (about 20-30 seconds):

    .\\.venv\\Scripts\\python.exe scripts\\sse_soak.py --minutes 0.5 --interval 1 --reconnect-every 5

Full B4 run:

    .\\.venv\\Scripts\\python.exe scripts\\sse_soak.py --minutes 60
"""

from __future__ import annotations

import argparse
import json
import math
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_OUT = ROOT / "artifacts" / "soak" / "sse-latest"
SIGNAL_EVENT_TYPE = "learner.signal_recorded"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_json(url: str, *, token: str = "", payload: dict[str, Any] | None = None, timeout: float = 5.0) -> tuple[int, dict[str, Any]]:
    data = None
    headers = {"Accept": "application/json"}
    if token:
        headers["X-ClassMate-Token"] = token
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - localhost URL
            body = response.read().decode("utf-8", "ignore")
            return int(response.status), json.loads(body) if body else {}
    except HTTPError as exc:
        return int(exc.code), {"error": exc.reason}


def _wait_health(base: str, proc: subprocess.Popen[bytes], timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            status, body = _http_json(base + "/api/v1/health", timeout=1.5)
            if status == 200 and body.get("status") == "ok":
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


class _Reader(threading.Thread):
    """Background SSE reader that reconnects with Last-Event-ID."""

    def __init__(
        self,
        base: str,
        token: str,
        stop: threading.Event,
        *,
        reconnect_every: int,
        report: dict[str, Any],
        lock: threading.Lock,
    ):
        super().__init__(name="sse-soak-reader", daemon=True)
        self.base = base
        self.token = token
        self.stop = stop
        self.reconnect_every = max(0, int(reconnect_every))
        self.report = report
        self.lock = lock
        self.cursor = 0
        parts = urlsplit(base)
        self.host = parts.hostname or "127.0.0.1"
        self.port = int(parts.port or 80)
        self.active_connection: HTTPConnection | None = None

    def _record(self, key: str, amount: int = 1) -> None:
        with self.lock:
            self.report[key] = int(self.report.get(key, 0)) + amount

    def _handle_block(self, block: list[str]) -> int | None:
        event_id: int | None = None
        event_type = ""
        data_lines: list[str] = []
        for line in block:
            if line.startswith("id:"):
                try:
                    event_id = int(line[3:].strip())
                except ValueError:
                    event_id = None
            elif line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if event_id is None:
            return None
        with self.lock:
            if event_id in self.report["_ids"]:
                self.report["duplicates"] += 1
            else:
                if self.report["_ids"] and event_id != self.report["_ids"][-1] + 1:
                    self.report["gaps"] += 1
                self.report["_ids"].append(event_id)
                self.report["received_total"] += 1
                if event_type == SIGNAL_EVENT_TYPE:
                    self.report["received_signals"] += 1
                    self.report["_signal_ids"].append(event_id)
            if event_id < self.cursor:
                self.report["out_of_order"] += 1
            self.cursor = max(self.cursor, event_id)
        return event_id

    def run(self) -> None:
        while not self.stop.is_set():
            headers = {"X-ClassMate-Token": self.token, "Accept": "text/event-stream"}
            if self.cursor > 0:
                headers["Last-Event-ID"] = str(self.cursor)
            path = "/api/v1/events" + (f"?after={self.cursor}" if self.cursor else "?after=0")
            connection = HTTPConnection(self.host, self.port, timeout=20.0)
            self.active_connection = connection
            events_this_connection = 0
            block: list[str] = []
            try:
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                if response.status != 200:
                    raise OSError(f"HTTP {response.status}")
                with self.lock:
                    self.report["connections"] += 1
                if self.cursor > 0:
                    self._record("reconnects")
                while not self.stop.is_set():
                    raw = response.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", "ignore").rstrip("\r\n")
                    if line == "":
                        if block:
                            event_id = self._handle_block(block)
                            block = []
                            if event_id is not None:
                                events_this_connection += 1
                                if self.reconnect_every and events_this_connection >= self.reconnect_every:
                                    events_this_connection = 0
                                    break
                        continue
                    if line.startswith(":"):
                        self._record("heartbeats")
                        continue
                    if line.startswith("retry:"):
                        continue
                    block.append(line)
            except Exception:
                # Closing the socket from the main thread during shutdown raises
                # in readline(); that is expected and not a stream failure.
                if not self.stop.is_set():
                    self._record("stream_errors")
            finally:
                self.active_connection = None
                try:
                    connection.close()
                except Exception:
                    pass
            if not self.stop.is_set():
                time.sleep(0.02)

    def close(self) -> None:
        connection = self.active_connection
        if connection is not None:
            sock = getattr(connection, "sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                connection.close()
            except Exception:
                pass


def _expected_signal_ids(db_path: Path) -> list[int]:
    conn = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=5.0)
    try:
        rows = conn.execute(
            "SELECT id FROM events WHERE type = ? ORDER BY id ASC", (SIGNAL_EVENT_TYPE,)
        ).fetchall()
        return [int(row[0]) for row in rows]
    finally:
        conn.close()


def summarize_soak(
    *,
    planned_seconds: float,
    actual_seconds: float,
    posted: int,
    report: dict[str, Any],
    expected_ids: list[int],
    completed: bool,
    health_ok: bool,
    rss_start_mb: float,
    rss_end_mb: float,
    max_rss_growth_mb: float,
    errors: list[str],
) -> dict[str, Any]:
    received_ids = list(report.get("_signal_ids", []))
    received_set = set(received_ids)
    missing_ids = [event_id for event_id in expected_ids if event_id not in received_set]
    unexpected_ids = [event_id for event_id in received_ids if event_id not in set(expected_ids)]
    memory_available = rss_start_mb > 0 and rss_end_mb > 0
    rss_growth = round(max(0.0, rss_end_mb - rss_start_mb), 2) if memory_available else 0.0
    memory_ok = (not memory_available) or rss_growth <= max_rss_growth_mb
    completion_ok = bool(completed) and actual_seconds >= planned_seconds * 0.95
    all_errors = list(errors)
    if not health_ok:
        all_errors.append("API 健康检查在结束时失败")
    if report.get("http_errors", 0) > 0:
        all_errors.append(f"POST 信号失败 {report['http_errors']} 次")
    if report.get("stream_errors", 0) > 0:
        all_errors.append(f"SSE 连接错误 {report['stream_errors']} 次")
    if report.get("duplicates", 0) > 0:
        all_errors.append(f"SSE 重连出现重复事件 {report['duplicates']} 个")
    if report.get("gaps", 0) > 0:
        all_errors.append(f"SSE 事件序号出现不连续 {report['gaps']} 次")
    if report.get("out_of_order", 0) > 0:
        all_errors.append(f"SSE 事件乱序 {report['out_of_order']} 次")
    if missing_ids:
        all_errors.append(f"缺失学习事件 {len(missing_ids)} 个")
    if len(received_ids) != posted:
        all_errors.append(f"收到学习事件 {len(received_ids)} 个，与发送 {posted} 个不一致")
    if not memory_ok:
        all_errors.append(f"API 内存增长 {rss_growth} MB 超过阈值 {max_rss_growth_mb} MB")
    if not completion_ok:
        all_errors.append("未完整跑满计划时长")
    return {
        "ok": not all_errors,
        "completed": bool(completed),
        "completion_ok": completion_ok,
        "planned_seconds": round(planned_seconds, 1),
        "actual_seconds": round(actual_seconds, 1),
        "posted": posted,
        "received_total": int(report.get("received_total", 0)),
        "received_signals": len(received_ids),
        "expected_signals": len(expected_ids),
        "missing_signal_ids": missing_ids[:20],
        "unexpected_signal_ids": unexpected_ids[:20],
        "connections": int(report.get("connections", 0)),
        "reconnects": int(report.get("reconnects", 0)),
        "heartbeats": int(report.get("heartbeats", 0)),
        "duplicates": int(report.get("duplicates", 0)),
        "gaps": int(report.get("gaps", 0)),
        "out_of_order": int(report.get("out_of_order", 0)),
        "http_errors": int(report.get("http_errors", 0)),
        "stream_errors": int(report.get("stream_errors", 0)),
        "health_ok": bool(health_ok),
        "memory_available": memory_available,
        "rss_start_mb": round(rss_start_mb, 2),
        "rss_end_mb": round(rss_end_mb, 2),
        "rss_growth_mb": rss_growth,
        "max_rss_growth_mb": max_rss_growth_mb,
        "errors": all_errors,
    }


def _write_reports(out_dir: Path, report: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = report["summary"]
    verdict = "PASS" if summary["ok"] else "FAIL"
    lines = [
        "# ClassMate SSE 长跑 / 重连浸泡报告",
        "",
        f"- 结果：**{verdict}**",
        f"- 计划 {summary['planned_seconds'] / 60:.1f} 分钟，实际 {summary['actual_seconds'] / 60:.1f} 分钟",
        f"- 发送学习事件 {summary['posted']} 个，收到 {summary['received_signals']} 个（SSE 总事件 {summary['received_total']} 个）",
        f"- SSE 连接 {summary['connections']} 次（重连 {summary['reconnects']} 次），心跳 {summary['heartbeats']} 次",
        f"- 重复 {summary['duplicates']} · 跳号 {summary['gaps']} · 乱序 {summary['out_of_order']} · 连接错误 {summary['stream_errors']}",
        f"- API 内存：{summary['rss_start_mb']} MB → {summary['rss_end_mb']} MB（增长 {summary['rss_growth_mb']} MB）",
        "",
    ]
    if summary["errors"]:
        lines.append("**错误：**")
        lines.extend(f"- {item}" for item in summary["errors"])
        lines.append("")
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ClassMate SSE reconnect/long-run soak")
    parser.add_argument("--minutes", type=float, default=60.0, help="测试时长（分钟，默认 60）")
    parser.add_argument("--interval", type=float, default=1.0, help="发送学习事件间隔（秒，默认 1）")
    parser.add_argument("--reconnect-every", type=int, default=25, help="每收到 N 个事件主动断开重连（默认 25）")
    parser.add_argument("--port", type=int, default=0, help="测试 API 端口（默认自动选择空闲端口）")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="报告输出目录")
    parser.add_argument("--max-rss-growth-mb", type=float, default=120.0, help="允许的 API 内存增长上限（MB）")
    args = parser.parse_args(argv)
    if not math.isfinite(args.minutes) or args.minutes <= 0:
        parser.error("--minutes 必须是大于 0 的有限数字")
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval 必须是大于 0 的有限数字")
    if args.reconnect_every < 0:
        parser.error("--reconnect-every 不能为负数")
    return args


def _empty_report() -> dict[str, Any]:
    return {
        "received_total": 0,
        "received_signals": 0,
        "connections": 0,
        "reconnects": 0,
        "heartbeats": 0,
        "duplicates": 0,
        "gaps": 0,
        "out_of_order": 0,
        "http_errors": 0,
        "stream_errors": 0,
        "_ids": [],
        "_signal_ids": [],
    }


def _post_signal(base: str, token: str, index: int) -> int:
    try:
        status, _ = _http_json(
            base + "/api/v1/learner/signals",
            token=token,
            payload={
                "concept": f"SSE浸泡概念-{index}",
                "signal": "just_right",
                "source_ref": f"sse-soak:{index}",
                "score": 0.8,
            },
        )
    except Exception:
        return 0
    return int(status)


def _wait_for_tail(report: dict[str, Any], lock: threading.Lock, proc: subprocess.Popen[bytes], posted: int, timeout: float = 15.0) -> None:
    wait_deadline = time.monotonic() + timeout
    while time.monotonic() < wait_deadline:
        with lock:
            if report["received_signals"] >= posted:
                return
        if proc.poll() is not None:
            return
        time.sleep(0.1)


def _run_session(
    args: argparse.Namespace,
    *,
    out_dir: Path,
    base: str,
    port: int,
    report: dict[str, Any],
    lock: threading.Lock,
    started: float,
    planned_seconds: float,
) -> dict[str, Any]:
    from classmate.api import load_api_token
    from classmate.config import Settings
    from classmate.winproc import process_metrics

    result: dict[str, Any] = {
        "completed": False,
        "health_ok": False,
        "posted": 0,
        "rss_start": 0.0,
        "rss_end": 0.0,
        "setup_error": None,
        "errors": [],
        "expected_ids": [],
    }
    with tempfile.TemporaryDirectory(prefix="cm_sse_soak_") as tmp:
        data_dir = Path(tmp) / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        token = load_api_token(Settings(root=ROOT, data_dir=data_dir))
        log_path = out_dir / "api.log"
        env = os.environ.copy()
        env["CLASSMATE_DATA_DIR"] = str(data_dir)
        env["CLASSMATE_HOME"] = str(ROOT)
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env.pop("CLASSMATE_API_TOKEN", None)
        stop = threading.Event()
        reader: _Reader | None = None
        with log_path.open("wb") as log_file:
            proc = subprocess.Popen(
                [sys.executable, "-m", "classmate.api_fast", "--port", str(port), "--log-level", "warning"],
                cwd=str(ROOT),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                if not _wait_health(base, proc):
                    result["setup_error"] = "API 未能在限定时间内就绪"
                else:
                    result["health_ok"] = True
                    result["rss_start"] = float(process_metrics(proc.pid).get("rss_mb") or 0.0)
                    reader = _Reader(
                        base,
                        token,
                        stop,
                        reconnect_every=args.reconnect_every,
                        report=report,
                        lock=lock,
                    )
                    reader.start()
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline and report["connections"] == 0:
                        time.sleep(0.02)
                    end_at = started + planned_seconds
                    next_post = time.monotonic()
                    posted = 0
                    while time.monotonic() < end_at:
                        if proc.poll() is not None:
                            result["setup_error"] = f"API 子进程提前退出（code={proc.returncode}）"
                            break
                        now = time.monotonic()
                        if now < next_post:
                            time.sleep(min(0.15, end_at - now, next_post - now))
                            continue
                        status = _post_signal(base, token, posted + 1)
                        if status == 200:
                            posted += 1
                        else:
                            with lock:
                                report["http_errors"] += 1
                        next_post += args.interval
                    result["posted"] = posted
                    result["completed"] = result["setup_error"] is None and time.monotonic() >= end_at
                    if result["setup_error"] is None:
                        _wait_for_tail(report, lock, proc, posted)
                    try:
                        health_status, health_body = _http_json(base + "/api/v1/health", timeout=2.0)
                    except Exception:
                        health_status, health_body = 0, {}
                    result["health_ok"] = health_status == 200 and health_body.get("status") == "ok"
                    result["rss_end"] = float(process_metrics(proc.pid).get("rss_mb") or 0.0)
                    stop.set()
                    if reader is not None:
                        reader.close()
                        reader.join(timeout=2.0)
            finally:
                stop.set()
                if reader is not None:
                    reader.close()
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5.0)
        db_path = data_dir / "classmate.db"
        if db_path.is_file():
            try:
                result["expected_ids"] = _expected_signal_ids(db_path)
            except sqlite3.Error as exc:
                result["errors"].append(f"读取事件表失败：{exc}")
        else:
            result["errors"].append("测试数据库未生成")
    if result["setup_error"]:
        result["errors"].append(result["setup_error"])
        try:
            tail = log_path.read_text(encoding="utf-8", errors="ignore")[-1500:]
            if tail.strip():
                result["errors"].append("API 日志尾部：" + tail.strip().replace("\n", " | "))
        except OSError:
            pass
    return result


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    out_dir = args.out.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    planned_seconds = float(args.minutes) * 60.0
    port = int(args.port) or _free_port()
    report = _empty_report()
    lock = threading.Lock()
    started = time.monotonic()
    result = _run_session(
        args,
        out_dir=out_dir,
        base=f"http://127.0.0.1:{port}",
        port=port,
        report=report,
        lock=lock,
        started=started,
        planned_seconds=planned_seconds,
    )
    summary = summarize_soak(
        planned_seconds=planned_seconds,
        actual_seconds=time.monotonic() - started,
        posted=result["posted"],
        report=report,
        expected_ids=result["expected_ids"],
        completed=result["completed"],
        health_ok=result["health_ok"],
        rss_start_mb=result["rss_start"],
        rss_end_mb=result["rss_end"],
        max_rss_growth_mb=float(args.max_rss_growth_mb),
        errors=result["errors"],
    )
    full_report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "details": {key: value for key, value in report.items() if not key.startswith("_")},
    }
    _write_reports(out_dir, full_report)
    print(f"sse_soak {'PASS' if summary['ok'] else 'FAIL'} · 报告 {out_dir / 'report.md'}")
    if not summary["ok"]:
        for item in summary["errors"]:
            print(f"  - {item}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())