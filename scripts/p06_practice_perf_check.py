"""P0-6 one-off practice perf check (isolated data dir, no HTTP server).

Measures, with the real Go toolchain and the configured text model:

- Hot Go compile/run repeats against the persistent GOCACHE.
- Service-layer submissions: first submission pays the model call; the
  identical repeat must hit the shared judge cache (≈ run stage only); a
  changed code pays a fresh run + judge.
- The pooled LLM client is reused across submissions (one registry entry).

Writes evidence to ``artifacts/self-check/latest/p06-practice-perf.json``.
A missing/unreachable model is recorded as ``mock`` with the reason instead of
being faked. Does not touch the user's existing data dir or any running server.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classmate.config import Settings  # noqa: E402
from classmate.code_runner import _persistent_go_cache, run_go_snippet  # noqa: E402
from classmate import llm as llm_module  # noqa: E402
from classmate.service import TaskService  # noqa: E402

OUT = ROOT / "artifacts" / "self-check" / "latest" / "p06-practice-perf.json"

CODE_A = 'package main\nimport "fmt"\nfunc main() {\n\tfmt.Println("hello p63")\n}\n'
CODE_B = 'package main\nimport "fmt"\nfunc main() {\n\tfmt.Println("hello p63 changed")\n}\n'
QUESTION = "写一个 Go 程序输出 hello p63"


def _run_once(service: TaskService, code: str, tag: str) -> dict:
    t0 = time.monotonic()
    result = service.submit_exercise(
        {"code": code, "question": QUESTION, "language": "go", "run_id": f"p06-{tag}"},
    )
    total = round(time.monotonic() - t0, 3)
    return {
        "total_seconds": total,
        "verdict": result.get("verdict"),
        "correct": result.get("correct"),
        "warnings": result.get("warnings"),
        "timings": result.get("timings", {}),
        "stdout": (result.get("stdout") or "")[:120],
        "exec_status": result.get("exec_status"),
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="classmate_p06_bench_"))
    settings = Settings.from_env(overrides={"data_dir": tmp, "profile_url": ""})

    block: dict = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "data_dir": str(tmp),
        "go_cache": str(_persistent_go_cache()),
        "model": settings.text_model,
        "endpoint_host": urlparse(settings.llm_base_url).netloc,
        "llm_configured": settings.llm_configured,
    }

    # Hot Go compile/run repeats (persistent GOCACHE is already warm).
    go_runs: list[float] = []
    go_status = ""
    for _ in range(3):
        t0 = time.monotonic()
        run = run_go_snippet(CODE_A, timeout=15)
        go_runs.append(round(time.monotonic() - t0, 3))
        go_status = str(getattr(run, "status", ""))
    block["go_run_hot"] = {"seconds": go_runs, "status": go_status, "stdout": run.stdout[:120]}

    # Cold/hot pair in an isolated empty GOCACHE: the persistent user cache is
    # never wiped for this measurement.
    cold_dir = Path(tempfile.mkdtemp(prefix="classmate_go_cold_"))
    os.environ["GOCACHE"] = str(cold_dir)
    t0 = time.monotonic()
    cold_run = run_go_snippet(CODE_A, timeout=30)
    cold_s = round(time.monotonic() - t0, 3)
    t0 = time.monotonic()
    hot_run = run_go_snippet(CODE_A, timeout=15)
    hot_s = round(time.monotonic() - t0, 3)
    os.environ.pop("GOCACHE", None)
    block["go_cache_cold_hot"] = {
        "cold_dir": str(cold_dir),
        "cold_seconds": cold_s,
        "cold_status": cold_run.status,
        "hot_seconds": hot_s,
        "hot_status": hot_run.status,
        "stdout": hot_run.stdout[:120],
    }

    service = TaskService(settings)
    stages: dict[str, dict] = {}
    try:
        stages["first"] = _run_once(service, CODE_A, "first")
        stages["repeat_same"] = _run_once(service, CODE_A, "repeat")
        stages["changed_code"] = _run_once(service, CODE_B, "changed")
        block["shared_client_registry_size"] = len(llm_module._shared_clients)
        block["source"] = "real"
    except Exception as exc:  # record honestly, keep Go numbers
        block["source"] = "mock"
        block["reason"] = f"{type(exc).__name__}: {exc}"
        block["stages_partial"] = stages
    else:
        block["stages"] = stages

    service.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(block, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(block, ensure_ascii=False, indent=2))
    return 0 if block.get("source") == "real" else 2


if __name__ == "__main__":
    raise SystemExit(main())
