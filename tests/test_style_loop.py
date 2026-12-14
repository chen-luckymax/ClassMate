"""The loop that the whole archive exists for.

A complaint in the student's own words has to survive the trip into the prompt
without being paraphrased, invented, or quietly dropped. These tests follow one
sentence the whole way — feedback -> slice -> rendered block -> teacher prompt —
because that is the only proof that "it knows my style" is not marketing.
"""

from classmate.archive import Archive, render_teaching_context
from classmate.config import Settings
from classmate.models import SectionSpec, SubtitleCue
from classmate.prompts import compact_teacher_user_prompt, teacher_user_prompt

WORDS = "别先讲概念，先给一段能跑的例子，再回头解释为什么。"


def _archive(tmp_path):
    return Archive(Settings(data_dir=tmp_path), path=tmp_path / "classmate.db")


def _ctx(tmp_path, scope: str = "global"):
    with _archive(tmp_path) as arc:
        return arc.context_for_section(concepts=("goroutine",), scope=scope)


def _style_context(tmp_path, scope: str = "global") -> str:
    """The same call the orchestrator makes, minus the run around it."""
    return render_teaching_context(_ctx(tmp_path, scope), placeholder=False)


def test_complaint_reaches_the_prompt_verbatim(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_feedback(run_id="r1", section_key="s02", comment=WORDS, dimension="layout")

    block = render_teaching_context(_ctx(tmp_path))

    assert WORDS in block
    prompt = teacher_user_prompt(
        learner={"known_languages": ["Go"]},
        title_hint="goroutine 调度",
        start=0.0,
        end=60.0,
        transcript="老师讲调度器。",
        approved_frames=[],
        style_context=block,
    )
    assert WORDS in prompt


def test_empty_archive_adds_nothing_to_the_prompt(tmp_path):
    baseline = teacher_user_prompt(
        learner={},
        title_hint="t",
        start=0.0,
        end=1.0,
        transcript="x",
        approved_frames=[],
    )
    block = _style_context(tmp_path)
    with_block = teacher_user_prompt(
        learner={},
        title_hint="t",
        start=0.0,
        end=1.0,
        transcript="x",
        approved_frames=[],
        style_context=block,
    )
    assert block == ""
    assert baseline == with_block


def test_only_active_rules_enter_the_slice(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_rule("每节末尾留三道自测题", dimension="layout", scope="global", status="pending")
        assert all(r["rule"] != "每节末尾留三道自测题" for r in arc.context_for_section()["rules"])

        rid = arc.all_rules("pending")[0]["id"]
        arc.set_rule_status(rid, "active")
        assert [r["rule"] for r in arc.context_for_section()["rules"]] == ["每节末尾留三道自测题"]

        arc.set_rule_status(rid, "retired")
        assert arc.context_for_section()["rules"] == []


def test_course_rule_does_not_leak_into_another_course(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_rule("这门课要多画时序图", dimension="image", scope="course:Go 并发", status="active")
        in_course = _style_context(tmp_path, scope="course:Go 并发")
        elsewhere = _style_context(tmp_path, scope="course:数据结构")
    assert "多画时序图" in in_course
    assert "多画时序图" not in elsewhere


def test_compact_prompt_carries_the_same_block(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_feedback(run_id="r2", comment=WORDS, dimension="tone")
    block = render_teaching_context(_ctx(tmp_path))
    prompt = compact_teacher_user_prompt(
        video_title="Go 并发入门",
        duration=600.0,
        learner={},
        sections=[SectionSpec(id="s01", index=1, title_hint="goroutine", start=0.0, end=300.0, cues=[SubtitleCue(0.0, 30.0, "调度器")])],
        approved_frames=[],
        style_context=block,
    )
    assert WORDS in prompt
