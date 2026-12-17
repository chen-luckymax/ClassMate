import importlib.util
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_soak_module():
    spec = importlib.util.spec_from_file_location("soak_check", ROOT / "scripts" / "soak_check.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _logs(exists=True, mtime=100.0):
    return [
        {
            "path": "desktop.err.log",
            "exists": exists,
            "size": 288 if exists else 0,
            "mtime": mtime if exists else None,
            "tracebacks": 0,
        }
    ]


def _sample(
    index,
    pid=100,
    rss=80.0,
    cpu=8.0,
    tracebacks=0,
    alive=True,
    web_ok=True,
    started_at=50.0,
    logs=None,
):
    return {
        "index": index,
        "elapsed_s": float(index * 10),
        "pid": pid,
        "alive": alive,
        "rss_mb": rss,
        "pagefile_mb": 120.0,
        "cpu_s": float(index * 0.8),
        "cpu_pct_1core": None if index == 0 else cpu,
        "started_at": started_at,
        "web_ok": web_ok,
        "tracebacks_total": tracebacks,
        "logs": logs if logs is not None else _logs(),
    }


def test_soak_summary_flags_pid_change_memory_growth_and_new_tracebacks():
    soak = _load_soak_module()

    stable = soak.summarize(
        [_sample(0), _sample(1, rss=80.4), _sample(2, rss=80.5), _sample(3, rss=80.6)],
        planned_seconds=30.0,
        initial_tracebacks=2,
        completed=True,
    )
    assert stable["ok"] is True
    assert stable["pid_changes"] is False
    assert stable["cpu_pct_1core_avg"] == 8.0
    assert stable["actual_seconds"] == 30.0
    assert stable["logs_ok"] is True

    broken = soak.summarize(
        [
            _sample(0, pid=100, rss=80.0, tracebacks=2),
            _sample(1, pid=200, rss=260.0, tracebacks=3, web_ok=False, started_at=500.0, logs=_logs(mtime=510.0)),
        ],
        planned_seconds=10.0,
        initial_tracebacks=2,
        completed=True,
    )
    assert broken["ok"] is False
    assert broken["pid_changes"] is True
    assert broken["new_tracebacks"] == 1
    assert broken["web_ok_all"] is False
    assert broken["memory_ok"] is False
    assert broken["logs_ok"] is True


def test_soak_summary_requires_full_duration_and_fresh_logs():
    soak = _load_soak_module()

    interrupted = soak.summarize([_sample(0)], planned_seconds=3600.0, completed=False)
    assert interrupted["ok"] is False
    assert interrupted["completion_ok"] is False
    assert interrupted["completed"] is False
    assert any("未完成" in w or "中断" in w for w in interrupted["warnings"])

    too_short = soak.summarize(
        [_sample(0), _sample(1), _sample(2), _sample(3)],
        planned_seconds=3600.0,
        completed=True,
    )
    assert too_short["ok"] is False
    assert too_short["completion_ok"] is False

    missing_logs = soak.summarize(
        [_sample(0, logs=_logs(exists=False)), _sample(1, logs=_logs(exists=False))],
        planned_seconds=20.0,
        completed=True,
    )
    assert missing_logs["ok"] is False
    assert missing_logs["logs_ok"] is False
    assert any("日志" in w for w in missing_logs["warnings"])

    stale_logs = soak.summarize(
        [_sample(0, logs=_logs(mtime=10.0)), _sample(1, logs=_logs(mtime=10.0))],
        planned_seconds=20.0,
        completed=True,
    )
    assert stale_logs["ok"] is False
    assert stale_logs["logs_fresh"] is False


def test_soak_low_risk_edges(tmp_path):
    soak = _load_soak_module()

    # 日志被截断后重新出现的 Traceback 也要计入（旧做法 max(total)-initial 会漏掉）。
    trunc_logs_1 = [{"path": "desktop.err.log", "exists": True, "size": 100, "mtime": 100.0, "tracebacks": 1}]
    trunc_logs_2 = [{"path": "desktop.err.log", "exists": True, "size": 100, "mtime": 101.0, "tracebacks": 2}]
    truncated = soak.summarize(
        [
            _sample(0, logs=trunc_logs_1),
            _sample(1, logs=trunc_logs_2),
            _sample(2, logs=trunc_logs_2),
        ],
        planned_seconds=20.0,
        initial_tracebacks=5,
        completed=True,
        initial_logs={"desktop.err.log": 5},
    )
    assert truncated["new_tracebacks"] == 2
    assert truncated["ok"] is False

    # 权限受限拿不到内存时不能误判内存稳定。
    no_memory = soak.summarize(
        [_sample(0, rss=0.0), _sample(1, rss=0.0)],
        planned_seconds=10.0,
        completed=True,
    )
    assert no_memory["memory_ok"] is False
    assert no_memory["ok"] is False
    assert any("内存采样" in w for w in no_memory["warnings"])

    # 瞬时读失败/缺失不能被当成「截断到 0」：2 -> 缺失 -> 2 应计 0 个新增。
    missing_logs = [{"path": "desktop.err.log", "exists": False, "readable": False, "size": 0, "mtime": None, "tracebacks": 0}]
    present_logs = [{"path": "desktop.err.log", "exists": True, "readable": True, "size": 100, "mtime": 100.0, "tracebacks": 2}]
    transient_log = soak.summarize(
        [
            _sample(0, logs=present_logs),
            _sample(1, logs=missing_logs),
            _sample(2, logs=present_logs),
        ],
        planned_seconds=20.0,
        initial_tracebacks=2,
        completed=True,
        initial_logs={"desktop.err.log": 2},
    )
    assert transient_log["new_tracebacks"] == 0 and transient_log["ok"] is True
    unreadable = soak.summarize(
        [
            _sample(0, logs=present_logs),
            _sample(1, logs=[{"path": "desktop.err.log", "exists": True, "readable": False, "size": 100, "mtime": 100.0, "tracebacks": 0}]),
            _sample(2, logs=present_logs),
        ],
        planned_seconds=20.0,
        initial_tracebacks=2,
        completed=True,
        initial_logs={"desktop.err.log": 2},
    )
    assert unreadable["new_tracebacks"] == 0 and unreadable["ok"] is True

    # 权限受限或最后一帧瞬时读日志失败时，不能把正常日志误判为缺失。
    transient = soak.summarize(
        [
            _sample(0),
            _sample(1, logs=[{"path": "desktop.err.log", "exists": False, "size": 0, "mtime": None, "tracebacks": 0}]),
        ],
        planned_seconds=10.0,
        completed=True,
    )
    assert transient["logs_ok"] is True and transient["ok"] is True

    # nan / 负值参数必须被 argparse 拒绝，而不是进入无限采样。
    for bad in ("nan", "inf", "0", "-5"):
        try:
            soak.main(["--minutes", bad, "--out", str(tmp_path)])
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError(f"--minutes {bad} 应该被拒绝")
        try:
            soak.main(["--minutes", "0.01", "--interval", bad, "--out", str(tmp_path)])
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError(f"--interval {bad} 应该被拒绝")


def test_winproc_process_alive_and_metrics_are_consistent():
    from classmate.winproc import process_alive, process_metrics

    assert process_alive(os.getpid()) is True
    assert process_alive(0) is False
    assert process_alive(99999999) is False
    metrics = process_metrics(os.getpid())
    assert metrics["alive"] is True
    assert metrics["error"] is None
    if os.name == "nt":
        assert metrics["rss_mb"] > 0
        assert metrics["started_at"] > 0