"""Shared Tk-free practice helpers used by the Qt ask card."""

from __future__ import annotations

from pathlib import Path


from classmate.practice_bank import (
    describe_result,
    load_run_exercises,
    result_body,
    submit_exercise,
)
from classmate.exercises import ExerciseStarter

NOTE = """# Go 结构体

## 练习

![代码](figures/code_04.png)

运行结果：

![结果](figures/run_04.png)

- 改这里：把 `Age` 那行的 tag 改成 `json:"age,omitempty"`。

```go
package main

func main() {}
```
"""


def _exercise(
    *,
    code: str = "package main\n\nfunc main() {}\n",
    question: str = "改这里。\n\n运行结果：\n\n![](figures/run_04.png)\n",
    key: str = "k1",
    index: int = 0,
) -> ExerciseStarter:
    return ExerciseStarter(
        key=key,
        title="练习",
        source="17.结构体tag",
        question=question,
        code=code,
        language="go",
        index=index,
    )


def test_submit_exercise_routes_through_task_service(monkeypatch) -> None:
    import classmate.service as service

    calls: dict = {}

    class FakeService:
        def __init__(self, settings):
            calls["settings"] = settings

        def submit_exercise(self, payload, *, progress=None):
            calls["payload"] = payload
            calls["progress"] = progress
            return {"ok": True, "verdict": "correct"}

    monkeypatch.setattr(service, "TaskService", FakeService)
    settings = object()
    exercise = _exercise(question="题面", code="package main")
    result = submit_exercise(settings, run_id="run1", exercise=exercise, code="package main\n// edited")
    assert result["verdict"] == "correct"
    assert calls["settings"] is settings
    assert calls["payload"] == {
        "code": "package main\n// edited",
        "question": "题面",
        "language": "go",
        "run_id": "run1",
    }


def test_load_run_exercises_from_note(tmp_path: Path) -> None:
    work = tmp_path / "run1"
    work.mkdir()
    (work / "note.md").write_text(NOTE, encoding="utf-8")
    items = load_run_exercises(work)
    assert len(items) == 1
    assert items[0].code.startswith("package main")
    assert "omitempty" in items[0].question


def test_load_run_exercises_missing_note_is_empty(tmp_path: Path) -> None:
    assert load_run_exercises(tmp_path / "nope") == []
    assert load_run_exercises(tmp_path) == []


def test_describe_result_maps_each_verdict() -> None:
    assert describe_result({"ok": True, "verdict": "correct"})[0] == "做对了"
    assert describe_result({"ok": True, "verdict": "incorrect"})[0] == "还不对，再改改"
    assert "没跑起来" in describe_result({"ok": True, "verdict": "blocked"})[0]
    assert "判断不了对错" in describe_result({"ok": True, "verdict": "uncertain"})[0]
    # Missing/unknown verdict degrades to "uncertain", never to a pass.
    assert describe_result({"ok": True})[0] == describe_result({"ok": True, "verdict": "whatever"})[0]
    failed = describe_result({"ok": False, "error": "boom"})
    assert "boom" in failed[0]


def test_result_body_shows_output_then_plain_explanation() -> None:
    correct = {
        "ok": True,
        "verdict": "correct",
        "correct": True,
        "feedback": "改对了。",
        "stdout": '{"name":"fengfeng"}',
        "stderr": "harmless warning",
    }
    body = result_body(correct)
    assert body.index("你的程序运行后输出了这些") < body.index("改对了")
    assert "程序报错了" not in body

    wrong = {
        "ok": True,
        "verdict": "incorrect",
        "correct": False,
        "feedback": "还差一处。",
        "stderr": "./main.go:2:1: syntax error",
    }
    body = result_body(wrong)
    assert "程序报错了" in body and "syntax error" in body
    assert "报错是什么意思" in body and "语法写错了" in body

    assert "boom" in result_body({"ok": False, "error": "boom"})
    assert "错题本" in result_body({"ok": True, "verdict": "incorrect", "correct": False, "pitfall_recorded": True})
    assert "降级" in result_body({"ok": True, "verdict": "uncertain", "warnings": ["judge_failed:Timeout"]})
    assert "暂时不能断定对错" in result_body({"ok": True})
