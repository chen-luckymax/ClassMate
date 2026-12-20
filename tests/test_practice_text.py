"""Plain-language practice wording: shared by the web card and the desktop window."""

from classmate.practice_text import (
    explain_error,
    history_label,
    result_view,
    statement_guide,
    verdict_view,
)


def test_statement_guide_splits_three_steps_and_keeps_rest():
    statement = (
        "下面程序想输出 name 和 age：\n"
        "```go\npackage main\n```\n"
        "- 改这里：把 `Age` 的 tag 改成 `json:\"age,omitempty\"`。\n"
        "- 改完会看到：age 为 0 时不再出现。\n"
        "- 为什么：omitempty 会在值为空时丢掉字段。\n"
    )
    guide = statement_guide(statement)
    assert 'json:"age,omitempty"' in guide["goal"]
    assert "age 为 0" in guide["expect"]
    assert "omitempty" in guide["why"]
    assert "package main" in guide["other"]


def test_statement_guide_without_markers_is_all_other():
    guide = statement_guide("写一个函数返回两数之和。")
    assert guide["goal"] == guide["expect"] == guide["why"] == ""
    assert guide["other"] == "写一个函数返回两数之和。"


def test_result_view_orders_output_error_hint_feedback():
    result = {
        "ok": True,
        "verdict": "incorrect",
        "correct": False,
        "stdout": "hello",
        "stderr": "panic: runtime error: index out of range [3] with length 3",
        "feedback": "循环多跑了一次。",
        "pitfall_recorded": True,
    }
    view = result_view(result)
    assert view["title"] == "还不对，再改改" and view["tone"] == "error"
    kinds = [block["kind"] for block in view["blocks"]]
    assert kinds == ["output", "error", "hint", "feedback"]
    assert "越界" in view["blocks"][2]["text"]
    assert any("错题本" in note for note in view["notes"])


def test_result_view_correct_hides_stderr_and_adds_fallback_feedback():
    view = result_view(
        {"ok": True, "verdict": "correct", "correct": True, "stdout": "ok", "stderr": "warning: unused"}
    )
    kinds = [block["kind"] for block in view["blocks"]]
    assert kinds == ["output", "feedback"]
    assert view["blocks"][-1]["text"]  # never an empty explanation


def test_result_view_failed_submission_keeps_error_detail():
    view = result_view({"ok": False, "error": "boom"})
    assert view["title"] == "提交失败"
    assert view["detail"] == "boom"
    assert view["blocks"] == []


def test_verdict_unknown_degrades_to_uncertain():
    assert verdict_view({"ok": True, "verdict": "whatever"}) == verdict_view({"ok": True})


def test_explain_error_maps_common_go_failures():
    assert "下标" in explain_error("./main.go:10:2: index out of range [5] with length 3")
    assert "nil" in explain_error("panic: runtime error: invalid memory address or nil pointer dereference")
    assert "声明了但一直没用" in explain_error("./main.go:5:2: declared and not used: x")
    assert "import" in explain_error("./main.go:3:2: imported and not used: \"fmt\"")
    assert "语法" in explain_error("./main.go:2:1: syntax error: unexpected newline")
    assert "没定义" in explain_error("./main.go:8:9: undefined: fmt")
    assert "文件名和行号" in explain_error("something odd happened")


def test_history_label_translates_verdict_and_error_kind():
    label = history_label({"created_at": "2026-12-16T11:39:00", "verdict": "incorrect", "error_kind": "wrong_output"})
    assert "还不对" in label and "输出和题目要求不一致" in label
    assert "未判定" in history_label({"verdict": "uncertain"})


def test_result_view_dedups_repeated_output_lines():
    view = result_view(
        {
            "ok": True,
            "verdict": "incorrect",
            "correct": False,
            "stdout": "hello\nhello",
            "stderr": "panic: x\npanic: x",
            "feedback": "还差一处。",
        }
    )
    blocks = {b["kind"]: b for b in view["blocks"]}
    assert blocks["output"]["text"] == "hello"
    assert blocks["error"]["text"] == "panic: x"


def test_result_view_drops_stdout_when_stderr_echoes_it():
    view = result_view(
        {
            "ok": True,
            "verdict": "incorrect",
            "correct": False,
            "stdout": "ok",
            "stderr": "ok\n./main.go:2:1: syntax error",
            "feedback": "还差一处。",
        }
    )
    kinds = [b["kind"] for b in view["blocks"]]
    assert "output" not in kinds
    error = next(b for b in view["blocks"] if b["kind"] == "error")
    assert "ok" in error["text"] and "syntax error" in error["text"]


def test_result_view_blocks_carry_section_layers():
    view = result_view(
        {
            "ok": True,
            "verdict": "incorrect",
            "correct": False,
            "stdout": "hello",
            "stderr": "./main.go:2:1: syntax error",
            "feedback": "还差一处。",
        }
    )
    sections = {b["kind"]: b["section"] for b in view["blocks"]}
    assert sections == {"output": "output", "error": "error", "hint": "insight", "feedback": "action"}