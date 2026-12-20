"""P6.3 real-LLM practice grading benchmark.

Runs one Go submission through ``PracticeGrader`` with the configured text
model (no expected output, so the model judge path is exercised) and an
identical second submission that should hit the 600s judge cache. The result
is merged into ``artifacts/self-check/latest/p63-practice-timing.json`` under
``real_llm_judge``. If the model is not configured the block is marked
``mock`` with the reason; API keys are never written.

    .venv/Scripts/python.exe scripts/p63_practice_llm_bench.py
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classmate.config import Settings  # noqa: E402
from classmate.llm import OpenAICompatibleClient  # noqa: E402
from classmate.practice import PracticeGrader  # noqa: E402
from classmate.teacher import Teacher  # noqa: E402

OUT = ROOT / "artifacts" / "self-check" / "latest" / "p63-practice-timing.json"
CODE = "package main\nimport \"fmt\"\nfunc main() {\n\tfmt.Println(\"hello p63\")\n}\n"
QUESTION = "写一个 Go 程序输出 hello p63"


class _CountingTeacher:
    def __init__(self, inner: Teacher) -> None:
        self.inner = inner
        self.calls = 0

    def grade_exercise(self, **kwargs):
        self.calls += 1
        return self.inner.grade_exercise(**kwargs)


def main() -> int:
    settings = Settings.from_env()
    payload = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    block: dict = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "model": settings.text_model,
        "endpoint_host": urlparse(settings.llm_base_url).netloc,
    }
    if not settings.llm_configured:
        block.update({"source": "mock", "reason": "LLM 未配置"})
        payload["real_llm_judge"] = block
        OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print("LLM not configured; wrote mock block")
        return 2

    teacher = _CountingTeacher(Teacher(settings, OpenAICompatibleClient(settings)))
    grader = PracticeGrader(teacher=teacher)
    try:
        t0 = time.monotonic()
        first = grader.submit(code=CODE, question=QUESTION, use_llm=True)
        first_s = round(time.monotonic() - t0, 3)
        calls_after_first = teacher.calls
        t0 = time.monotonic()
        repeat = grader.submit(code=CODE, question=QUESTION, use_llm=True)
        repeat_s = round(time.monotonic() - t0, 3)
        block.update(
            {
                "source": "real",
                "first_seconds": first_s,
                "first_timings": first.get("timings", {}),
                "first_verdict": first["verdict"],
                "teacher_calls_after_first": calls_after_first,
                "repeat_seconds": repeat_s,
                "repeat_timings": repeat.get("timings", {}),
                "repeat_verdict": repeat["verdict"],
                "repeat_warnings": repeat["warnings"],
                "teacher_calls_total": teacher.calls,
                "note": "包含真实 go 编译运行 + 真实模型 JSON 批改；重复提交命中进程共享 judge 缓存（运行/判题/格式化耗时见 timings）",
            }
        )
    except Exception as exc:  # noqa: BLE001 - record real failure honestly
        block.update({"source": "mock", "reason": f"{type(exc).__name__}: {exc}"})
    payload["real_llm_judge"] = block
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(block, ensure_ascii=False, indent=2))
    return 0 if block.get("source") == "real" else 2


if __name__ == "__main__":
    raise SystemExit(main())