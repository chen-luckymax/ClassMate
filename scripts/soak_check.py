"""Lightweight soak / performance monitor for the running desktop + web services.

Use it while actually studying with ClassMate for a real one-hour trial:

    .\\.venv\\Scripts\\python.exe scripts\\soak_check.py --minutes 60

It samples the desktop pet process (memory / CPU / alive / pid stability), the
local API health endpoint (``127.0.0.1:8788/api/v1/health``) and Traceback counts
across the desktop/API logs written under ``data/logs``, then writes JSON +
Markdown reports under ``artifacts/soak/latest``.  No third-party dependency is
required on Windows.  For SSE reconnect soak use ``scripts/sse_soak.py``.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.winproc import process_metrics  # noqa: E402

DEFAULT_STATE = ROOT / "data" / "desktop_state.json"
DEFAULT_LOGS = (
    ROOT / "data" / "logs" / "desktop.err.log",
    ROOT / "data" / "logs" / "desktop.out.log",
    ROOT / "data" / "logs" / "desktop.log",
    ROOT / "data" / "logs" / "api.jsonl",
)
DEFAULT_OUT = ROOT / "artifacts" / "soak" / "latest"
WEB_HEALTH_URL = "http://127.0.0.1:8788/api/v1/health"
TRACEBACK_MARKER = "Traceback (most recent call last)"
MIN_COMPLETION_RATIO = 0.95
LOG_FRESH_TOLERANCE = 30.0


def _safe_pid(value: Any) -> int:
    try:
        pid = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return pid if pid > 0 else 0


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _web_health(url: str) -> bool:
    try:
        with urlopen(url, timeout=3) as response:  # noqa: S310 - localhost URL
            if response.status != 200:
                return False
            raw = response.read().decode("utf-8", "ignore").strip()
    except Exception:
        return False
    if raw == "ok":
        return True
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return False
    if not isinstance(data, dict) or data.get("status") != "ok":
        return False
    db = data.get("db")
    return not isinstance(db, dict) or bool(db.get("ok", True))


def _log_snapshot(paths: tuple[Path, ...] | list[Path]) -> tuple[list[dict[str, Any]], int]:
    items: list[dict[str, Any]] = []
    total = 0
    for path in paths:
        try:
            stat = path.stat()
            exists = path.is_file()
        except OSError:
            stat = None
            exists = False
        count = 0
        readable = False
        if exists:
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
                count = text.count(TRACEBACK_MARKER)
                readable = True
            except OSError:
                # 文件存在但被短暂占用/杀毒锁住：保留 exists=True，标记不可读，避免被当成截断重置基线。
                readable = False
        items.append(
            {
                "path": str(path),
                "exists": exists,
                "readable": readable,
                "size": int(stat.st_size) if stat else 0,
                "mtime": round(float(stat.st_mtime), 3) if stat else None,
                "tracebacks": count,
            }
        )
        total += count
    return items, total


def _sample(
    index: int,
    started: float,
    state_path: Path,
    log_paths: tuple[Path, ...] | list[Path],
    web_url: str,
    prev_cpu: tuple[float, float, int] | None,
) -> tuple[dict[str, Any], tuple[float, float, int] | None]:
    state = _read_json(state_path)
    pid = _safe_pid(state.get("pid"))
    metrics = process_metrics(pid) if pid else {"alive": False, "rss_mb": 0.0, "pagefile_mb": 0.0, "cpu_s": 0.0, "started_at": 0.0, "access_limited": False, "error": "desktop_state 中没有 pid"}
    wall = time.monotonic()
    alive = bool(metrics.get("alive"))
    cpu_s = float(metrics.get("cpu_s") or 0.0)
    cpu_pct: float | None = None
    if alive and prev_cpu is not None and prev_cpu[2] == pid and wall > prev_cpu[0]:
        cpu_pct = round(max(0.0, (cpu_s - prev_cpu[1]) / (wall - prev_cpu[0]) * 100.0), 2)
    logs, tracebacks = _log_snapshot(log_paths)
    sample = {
        "index": index,
        "elapsed_s": round(wall - started, 2),
        "at": datetime.now().isoformat(timespec="seconds"),
        "pid": pid,
        "alive": alive,
        "rss_mb": metrics.get("rss_mb", 0.0),
        "pagefile_mb": metrics.get("pagefile_mb", 0.0),
        "cpu_s": round(cpu_s, 3),
        "cpu_pct_1core": cpu_pct,
        "started_at": metrics.get("started_at", 0.0),
        "access_limited": bool(metrics.get("access_limited")),
        "error": metrics.get("error"),
        "web_ok": _web_health(web_url),
        "logs": logs,
        "tracebacks_total": tracebacks,
        "panel_open": bool(state.get("panel_open")),
        "dnd": bool(state.get("dnd")),
        "pet_state": str(state.get("pet_state") or ""),
    }
    if alive:
        return sample, (wall, cpu_s, pid)
    return sample, None


def summarize(
    samples: list[dict[str, Any]],
    planned_seconds: float,
    initial_tracebacks: int = 0,
    *,
    completed: bool = False,
    initial_logs: dict[str, int] | None = None,
) -> dict[str, Any]:
    pids = [int(s["pid"]) for s in samples if s.get("pid")]
    alive_samples = [s for s in samples if s.get("alive")]
    rss = [float(s.get("rss_mb") or 0.0) for s in alive_samples]
    page = [float(s.get("pagefile_mb") or 0.0) for s in alive_samples]
    cpus = [float(s["cpu_pct_1core"]) for s in samples if s.get("cpu_pct_1core") is not None]
    tracebacks_end = max((int(s.get("tracebacks_total") or 0) for s in samples), default=0)
    if initial_logs is not None:
        previous = dict(initial_logs)
        new_tracebacks = 0
        for item in samples:
            for entry in item.get("logs") or []:
                if not entry.get("exists") or entry.get("readable") is False:
                    # 瞬时缺失/不可读不是截断：保持旧基线，等下次读到再比较。
                    continue
                path = str(entry.get("path") or "")
                current = int(entry.get("tracebacks") or 0)
                before = max(0, int(previous.get(path, 0)))
                # Normal growth counts the delta; a truncated/rotated log restarts from 0.
                new_tracebacks += current - before if current >= before else current
                previous[path] = current
        initial_tracebacks = sum(max(0, int(v)) for v in initial_logs.values())
    else:
        new_tracebacks = max(0, tracebacks_end - initial_tracebacks)
    pid_changes = len({pid for pid in pids}) > 1
    alive_all = bool(samples) and all(bool(s.get("alive")) for s in samples)
    web_ok_all = bool(samples) and all(bool(s.get("web_ok")) for s in samples)
    elapsed = float(samples[-1]["elapsed_s"]) if samples else 0.0
    completion_ok = bool(completed) and math.isfinite(planned_seconds) and planned_seconds > 0 and elapsed >= planned_seconds * MIN_COMPLETION_RATIO
    rss_start = rss[0] if rss else 0.0
    rss_end = rss[-1] if rss else 0.0
    rss_delta = round(rss_end - rss_start, 2)
    rss_limit = max(80.0, rss_start * 0.5) if rss_start else 80.0
    memory_available = any(value > 0.0 for value in rss)
    memory_ok = bool(rss) and memory_available and rss_delta <= rss_limit

    logs = list(samples[-1].get("logs") or []) if samples else []
    logs_present = any(bool(item.get("exists")) for item in logs)
    if samples and not logs_present:
        # 最后一帧可能正好撞上日志轮转/写入占用的瞬时 OSError：回退到最近一次成功快照。
        for sample in reversed(samples[:-1]):
            entries = list(sample.get("logs") or [])
            if any(bool(item.get("exists")) for item in entries):
                logs = entries
                logs_present = True
                break
    log_mtimes = [float(item["mtime"]) for item in logs if item.get("exists") and item.get("mtime")]
    started_values = [float(s["started_at"]) for s in samples if s.get("started_at")]
    process_started_at = max(started_values) if started_values else 0.0
    newest_log_mtime = max(log_mtimes) if log_mtimes else 0.0
    logs_fresh = True if not process_started_at else bool(newest_log_mtime and newest_log_mtime >= process_started_at - LOG_FRESH_TOLERANCE)
    logs_ok = bool(logs_present and logs_fresh)
    process_errors = sorted({str(s["error"]) for s in samples if s.get("error")})
    access_limited = any(bool(s.get("access_limited")) for s in samples)
    warnings: list[str] = []
    if access_limited:
        warnings.append("进程采样权限受限（已回退 limited），内存/CPU 指标可能不完整")
    if not memory_available:
        warnings.append("没有可用的内存采样（权限受限或进程未存活），无法判断内存是否稳定")
    if not logs_present:
        warnings.append("未找到桌面日志文件，无法检测新增 Traceback")
    elif not logs_fresh:
        warnings.append("桌面日志最后修改时间早于桌面进程启动时间，可能读的是旧日志")
    if pid_changes:
        warnings.append("桌面进程 PID 发生变化（可能重启或崩溃）")
    if samples and not alive_all:
        warnings.append("存在桌面进程不在线的采样")
    if process_errors:
        warnings.append("进程采样错误：" + "；".join(process_errors))
    if not completion_ok:
        warnings.append("采样未完成计划时长或被中断，不能作为完整浸泡结论")

    ok = (
        alive_all
        and web_ok_all
        and not pid_changes
        and new_tracebacks == 0
        and memory_ok
        and completion_ok
        and logs_ok
    )
    return {
        "ok": ok,
        "completed": bool(completed),
        "completion_ok": completion_ok,
        "planned_seconds": round(planned_seconds, 1),
        "actual_seconds": round(elapsed, 1),
        "samples": len(samples),
        "alive_all": alive_all,
        "web_ok_all": web_ok_all,
        "pid_changes": pid_changes,
        "pids": sorted(set(pids)),
        "rss_mb_start": rss_start,
        "rss_mb_end": rss_end,
        "rss_mb_max": max(rss) if rss else 0.0,
        "rss_delta_mb": rss_delta,
        "rss_limit_mb": round(rss_limit, 2),
        "pagefile_mb_end": page[-1] if page else 0.0,
        "cpu_pct_1core_avg": round(sum(cpus) / len(cpus), 2) if cpus else 0.0,
        "cpu_pct_1core_max": max(cpus) if cpus else 0.0,
        "tracebacks_initial": initial_tracebacks,
        "tracebacks_end": tracebacks_end,
        "new_tracebacks": new_tracebacks,
        "memory_ok": memory_ok,
        "memory_available": memory_available,
        "logs_ok": logs_ok,
        "logs_present": logs_present,
        "logs_fresh": logs_fresh,
        "access_limited": access_limited,
        "process_started_at": process_started_at,
        "logs": logs,
        "process_errors": process_errors,
        "warnings": warnings,
    }


def _write_reports(out_dir: Path, report: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = report["summary"]
    verdict = "PASS" if summary["ok"] else "FAIL"
    log_lines = []
    for item in summary.get("logs", []):
        status = "存在" if item.get("exists") else "缺失"
        log_lines.append(f"  - `{item.get('path')}`：{status}，{item.get('size', 0)} 字节，Traceback {item.get('tracebacks', 0)}")
    if not log_lines:
        log_lines.append("  - （无日志路径）")
    lines = [
        "# ClassMate 浸泡测试报告",
        "",
        f"- 结果：**{verdict}**",
        f"- 计划时长：{summary['planned_seconds'] / 60:.1f} 分钟；实际时长：{summary['actual_seconds'] / 60:.1f} 分钟；采样 {summary['samples']} 次",
        f"- 是否完整跑完：{'是' if summary['completed'] else '否（被中断）'}；时长达标：{'是' if summary['completion_ok'] else '否'}",
        f"- 桌面进程全程存活：{summary['alive_all']}；本地 API 健康全程正常：{summary['web_ok_all']}；PID 是否变化：{summary['pid_changes']}",
        f"- 内存（Working Set）：起始 {summary['rss_mb_start']} MB → 结束 {summary['rss_mb_end']} MB（峰值 {summary['rss_mb_max']} MB，增量 {summary['rss_delta_mb']} MB，阈值 {summary['rss_limit_mb']} MB）",
        f"- CPU（折算单核平均）：{summary['cpu_pct_1core_avg']}%，峰值 {summary['cpu_pct_1core_max']}%",
        f"- 新增日志 Traceback：{summary['new_tracebacks']}（日志可用：{summary['logs_ok']}）",
        "- 日志明细：",
        *log_lines,
        "",
    ]
    if summary.get("warnings"):
        lines.append("**告警：**")
        lines.extend(f"- {w}" for w in summary["warnings"])
        lines.append("")
    lines.append(
        "> 说明：CPU 百分比按单核折算（50fps 动画渲染会持续占用一定 CPU）；内存增量阈值取 80MB 与起始内存 50% 的较大值；"
        "只有完整跑满计划时长（≥95%）、日志可用且无新增 Traceback 才会判定 PASS。真实试用时请保持桌宠/网页正常运行，不要重启服务。"
    )
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClassMate desktop/web soak & performance monitor")
    parser.add_argument("--minutes", type=float, default=60.0, help="测试时长（分钟，默认 60）")
    parser.add_argument("--interval", type=float, default=30.0, help="采样间隔（秒，默认 30）")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE, help="desktop_state.json 路径")
    parser.add_argument(
        "--log",
        action="append",
        type=Path,
        dest="logs",
        default=None,
        help="日志路径，可重复传入；默认扫描 data/logs/desktop.err.log、desktop.out.log、desktop.log",
    )
    parser.add_argument("--web-url", default=WEB_HEALTH_URL, help="网页健康检查 URL")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="报告输出目录")
    args = parser.parse_args(argv)
    if not math.isfinite(args.minutes) or args.minutes <= 0:
        parser.error("--minutes 必须是大于 0 的有限数字")
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval 必须是大于 0 的有限数字")
    planned = float(args.minutes) * 60.0
    interval = float(args.interval)
    log_paths = tuple(args.logs) if args.logs else DEFAULT_LOGS
    started = time.monotonic()
    initial_snapshot, initial_tracebacks = _log_snapshot(log_paths)
    initial_logs = {str(item["path"]): int(item.get("tracebacks") or 0) for item in initial_snapshot}
    samples: list[dict[str, Any]] = []
    prev_cpu: tuple[float, float, int] | None = None
    index = 0
    completed = False
    print(f"soak_check 开始：{planned / 60:.1f} 分钟，每 {interval:.0f}s 采样一次", flush=True)
    try:
        while True:
            sample, prev_cpu = _sample(index, started, args.state, log_paths, args.web_url, prev_cpu)
            samples.append(sample)
            print(
                f"[{sample['elapsed_s']:7.1f}s] pid={sample['pid']} alive={sample['alive']} "
                f"rss={sample['rss_mb']}MB cpu={sample['cpu_pct_1core']}% web={sample['web_ok']} "
                f"tracebacks={sample['tracebacks_total']}",
                flush=True,
            )
            index += 1
            remaining = planned - (time.monotonic() - started)
            if remaining <= 0:
                completed = True
                break
            time.sleep(min(interval, remaining))
    except KeyboardInterrupt:
        print("收到中断，按已采样数据收口（将标记为未完成）…", flush=True)
    summary = summarize(samples, planned, initial_tracebacks, completed=completed, initial_logs=initial_logs)
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "summary": summary,
        "samples": samples,
    }
    _write_reports(args.out, report)
    print(f"soak_check 完成：{'PASS' if summary['ok'] else 'FAIL'} · 报告 {args.out / 'report.md'}", flush=True)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())