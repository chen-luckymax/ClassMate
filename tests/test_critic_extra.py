from classmate.critic import (
    check_code_blocks,
    check_compact_error_claims,
    check_errors_are_real,
    check_images,
    check_profile_reference,
    summary_checks,
)


def test_error_heading_variant_fails_closed():
    md = """## T [00:00]

**这一节解决什么问题**
x

**先跑起来**
```python
print(1)
```

**逐行拆解**
x

**和 Python 的区别**
x

### 会踩的坑
```text
panic: totally fabricated error
```

**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "字幕里没有这个报错")
    assert ok is False
    assert "totally fabricated" in detail


def test_missing_error_section_fails_closed():
    ok, detail = check_errors_are_real("**先跑起来**\n没有报错段落", "")
    assert ok is False
    assert "找不到" in detail
from classmate.critic import check_errors_are_real


def test_bold_subheading_inside_pitfalls_does_not_bypass_check():
    md = """## T [00:00]

**这一节解决什么问题**
x

**先跑起来**
x

**逐行拆解**
x

**和 Python 的区别**
x

**会踩的坑**
**错误 1**
```text
panic: totally fabricated error
```
原因：x
**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "字幕里没有这个报错")
    assert ok is False
    assert "totally fabricated" in detail


def test_error_output_tagged_as_go_is_not_compiled():
    ok, detail = check_code_blocks("```go\ndeclared and not used\n```")
    assert ok is not False, detail


def test_go_fragment_with_missing_context_is_not_a_compile_failure():
    ok, detail = check_code_blocks('```go\nstudents = map[int]string{1: "枫枫"}\n```')
    assert ok is True, detail
    assert "片段" in detail


def test_negated_no_error_sentence_is_ignored():
    md = """**会踩的坑**
这段编译一点不报错，`go run` 一跑就崩：
```go
package main
```
原因：nil map。改法：先 make。
**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "字幕里没有这个报错")
    assert ok is True, detail


def test_learner_pitfall_evidence_can_ground_error_text():
    md = """**会踩的坑**
declared and not used
原因：变量声明了不用。改法：用上它。
**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "declared and not used")
    assert ok is True, detail

def test_go_fragment_does_not_get_unused_fmt_import():
    ok, detail = check_code_blocks('```go\nm := make(map[string]string)\nm["name"] = "枫枫"\n```')
    assert ok is True, detail


def test_error_grounding_accepts_path_prefix_and_quoted_signature():
    md = """**会踩的坑**
./main.go:5:6: declared and not used: m
顺带提一句，同一个包里两个 `main` 函数也会报 `main redeclared`。
**试一试**
x
"""
    ok, detail = check_errors_are_real(md, "declared and not used\nmain redeclared")
    assert ok is True, detail


def test_compact_error_claim_requires_transcript_evidence():
    md = """# 结构体

## 1. 值接收者

普通说明。

## 2. 指针接收者

普通说明。

## 易错点

把值接收者改成指针接收者后，原来那句 `cannot use s (type Student) as type *Student` 需要一起改。

## 练习

只改一处。
"""
    ok, detail = check_compact_error_claims(md, "字幕里只讲了值接收者和指针接收者")
    assert ok is False
    assert "cannot use" in detail


def test_compact_error_claim_accepts_real_transcript_evidence():
    md = """# 结构体

## 1. 值接收者

普通说明。

## 2. 指针接收者

普通说明。

## 易错点

编译器会报 `cannot use s (type Student) as type *Student`。

## 练习

只改一处。
"""
    ok, detail = check_compact_error_claims(md, "这里编译器会报 cannot use s (type Student) as type *Student")
    assert ok is True, detail


def test_profile_reference_does_not_match_a_substring_of_an_english_word():
    """`go` inside `algorithm` used to count as "the note used the learner's history"."""
    ok, detail = check_profile_reference(
        "This algorithm is good and the algorithm is a good one.",
        {"known_languages": ["go"]},
    )
    assert ok is False
    assert "没有引用" in detail


def test_profile_reference_matches_a_whole_word():
    ok, detail = check_profile_reference(
        "这段代码用 Go 写了一个 map 的例子。",
        {"known_languages": ["Go"]},
    )
    assert ok is True


def test_profile_reference_still_matches_chinese_concepts():
    ok, detail = check_profile_reference(
        "这里复习一下闭包。",
        {"learned_concepts": ["闭包"]},
    )
    assert ok is True


def test_caption_overlap_needs_a_real_share_of_the_caption():
    """One shared bigram ("代码") no longer clears an unrelated caption."""
    frame = {
        "markdown_path": "images/a.jpg",
        "caption_hint": "代码编辑器截图，屏幕上是一段代码",
        "reason": "屏幕上是一段代码",
    }
    ok, detail = check_images(
        "![这段代码演示了 map 并发写入导致的 fatal error](images/a.jpg)",
        [frame],
    )
    assert ok is False
    assert "重合度低" in detail


def test_caption_overlap_accepts_a_faithful_caption():
    frame = {
        "markdown_path": "images/a.jpg",
        "caption_hint": "代码编辑器里是一段 Go 结构体定义",
        "reason": "屏幕上显示结构体定义",
    }
    ok, detail = check_images(
        "![代码编辑器里是一段 Go 结构体定义](images/a.jpg)",
        [frame],
    )
    assert ok is True, detail


def test_summary_checks_counts_what_actually_ran():
    reports = [
        {
            "verdict": "revise",
            "checks": {"single_title": True, "required_labels": False, "length_ok": True},
        },
        {"verdict": "pass", "checks": {"single_title": True, "required_labels": True}},
    ]
    summary = summary_checks(reports)
    assert summary["checks_automated"] == 3
    assert summary["checks_declared"] == 3 + len(summary["not_automated"])
    assert summary["checks_failed"]["required_labels"] == 1
    assert summary["checks_failed"]["length_ok"] == 0


def test_summary_checks_agrees_with_compact_validator_output():
    from classmate.note_supervisor import validate_compact_note

    report = validate_compact_note("## x\n", [], {})
    summary = summary_checks([report])
    assert summary["checks_automated"] == len(report["checks"])


MEETING_SECTION_MD = """## 迁移范围        [00:00]

**这段在说什么**
张伟在讲旧网关的超时问题，提议先迁回调。

**定下了什么**
先迁回调，对账留到第二阶段。

**谁负责 / 什么时候**
张伟负责回调迁移，下月 15 日前完成。

**这一段认领了什么**
这段没有认领。

**分歧或风险**
李娜担心双写期间对账口径不一致。
"""


def _review_meeting_section(*, scenario):
    from classmate.config import Settings
    from classmate.critic import Critic
    from classmate.models import SectionDraft, SectionSpec

    spec = SectionSpec(id="s1", index=1, start=0.0, end=600.0, title_hint="迁移范围")
    draft = SectionDraft(id="s1", index=1, title="迁移范围", start=0.0, end=600.0, markdown=MEETING_SECTION_MD)
    learner = {"known_languages": ["Go"], "pitfalls_hit": [{"error": "undefined: Info"}]}
    return Critic(Settings()).review(draft, spec, learner, scenario=scenario)


def test_meeting_section_passes_under_meeting_scenario():
    """The sectioned fallback used to grade minutes against the lecture skeleton."""
    from classmate.scenarios import MEETING

    report = _review_meeting_section(scenario=MEETING)
    assert report["checks"]["structure_complete"] is True
    assert "errors_are_real" not in report["checks"]
    assert "respects_learner_profile" not in report["checks"]
    assert report["verdict"] == "pass", report


def test_same_meeting_section_fails_under_course_scenario():
    """Discrimination: the scenario must actually change the verdict."""
    from classmate.scenarios import COURSE

    report = _review_meeting_section(scenario=COURSE)
    assert report["checks"]["structure_complete"] is False
    assert any("缺少固定小节" in item for item in report["issues"])
    assert "errors_are_real" in report["checks"]
    assert report["verdict"] == "revise"
