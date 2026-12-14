from classmate.critic import _error_head, check_errors_are_real


def test_error_inside_reason_sentence_is_not_skipped():
    md = """**会踩的坑**
panic: totally fabricated error，原因：没初始化
**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "字幕里没有这个报错")
    assert ok is False, "含“原因”的行不能整行跳过"
    assert "fabricated" in detail


def test_fix_sentence_after_pipe_still_checks_error_head():
    md = """**会踩的坑**
undefined: fmt.Println 改法：先 import
**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "")
    assert ok is False
    assert "undefined" in detail


def test_pure_explanation_line_is_legitimately_skipped():
    md = """**会踩的坑**
原因：变量声明了不用。改法：用上它。
**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "")
    assert ok is True, detail


def test_error_head_keeps_error_and_drops_explanation():
    assert _error_head("panic: bad map，原因：没 make").startswith("panic: bad map")
    assert _error_head("原因：x。改法：y") == ""
    assert _error_head("./main.go:5:6: declared and not used: m") == "./main.go:5:6: declared and not used: m"
