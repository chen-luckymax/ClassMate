"""Desktop practice window: the Tk-free helpers and a real Tk construction probe."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from classmate.desktop_practice import (
    PracticeWindow,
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

        def submit_exercise(self, payload):
            calls["payload"] = payload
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


def test_practice_window_shows_clean_statement_and_result(tk_root) -> None:
    root = tk_root
    done: list[dict] = []
    win = PracticeWindow(
        root,
        settings=None,
        run={"run_id": "r1", "title": "Go 结构体"},
        exercises=[_exercise()],
        submit=lambda **kw: {
            "ok": True,
            "verdict": "correct",
            "correct": True,
            "feedback": "改对了。",
            "stdout": "ok",
        },
        on_done=done.append,
    )
    try:
        assert win.top.title().startswith("课伴")
        # 图片和空的「运行结果：」标签不进题面
        assert win.statement.get("1.0", "end-1c") == "改这里。"
        assert win.code_text.get("1.0", "end-1c") == "package main\n\nfunc main() {}\n"

        win.code_text.insert("end", "\n// edited\n")
        win._on_submit()
        deadline = time.time() + 5
        while time.time() < deadline and not done:
            root.update()
            time.sleep(0.01)
        assert done and done[0]["verdict"] == "correct"
        assert win.status_var.get() == "做对了"
        assert "改对了" in win.result.get("1.0", "end-1c")
        assert str(win.submit_btn.cget("state")) == "normal"
    finally:
        win.close()


def test_practice_window_pick_and_empty_code_guard(tk_root) -> None:
    root = tk_root
    win = PracticeWindow(
        root,
        settings=None,
        run={"run_id": "r1", "title": "Go"},
        exercises=[
            _exercise(code="A", key="a"),
            _exercise(code="B", question="第二题", key="b", index=1),
        ],
        submit=lambda **kw: {"ok": True, "verdict": "uncertain"},
    )
    try:
        win._on_pick("2. 练习｜17.结构体tag")
        assert win.code_text.get("1.0", "end-1c") == "B"
        assert win.statement.get("1.0", "end-1c") == "第二题"

        win._reset_code()
        assert win.code_text.get("1.0", "end-1c") == "B"

        win.code_text.delete("1.0", "end")
        win._on_submit()
        assert "空" in win.status_var.get()
    finally:
        win.close()


def test_practice_window_surfaces_submit_crash_and_reenables_button(tk_root) -> None:
    def boom(**_kwargs):
        raise RuntimeError("sandbox down")

    win = PracticeWindow(
        tk_root,
        settings=None,
        run={"run_id": "r1", "title": "Go"},
        exercises=[_exercise()],
        submit=boom,
    )
    try:
        win._on_submit()
        deadline = time.time() + 5
        while time.time() < deadline and "提交失败" not in win.status_var.get():
            win.top.update()
            time.sleep(0.01)
        assert "提交失败" in win.status_var.get()
        assert "sandbox down" in win.status_var.get()
        assert str(win.submit_btn.cget("state")) == "normal"
    finally:
        win.close()


def test_practice_window_rejects_empty_exercises(tk_root) -> None:
    with pytest.raises(ValueError):
        PracticeWindow(tk_root, settings=None, run={"run_id": "r1"}, exercises=[])