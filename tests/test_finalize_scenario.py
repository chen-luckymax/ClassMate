"""The report must say which document shape produced the run.

Without this field a reader can only guess from the prose whether a `note.md`
came from a lecture, a meeting or a training session, and the UI cannot group
runs by type at all.
"""

import json
from pathlib import Path

from classmate.config import Settings
from classmate.models import SectionDraft, SubtitleCue
from classmate.orchestrator import Orchestrator
from classmate.profile import ProfileStore


def _finalize_once(tmp_path, scenario: str, drafts=None, warnings=None, llm=None, learner=None):
    settings = Settings(
        data_dir=tmp_path / "data",
        note_scenario=scenario,
        render_figures=False,
        execute_code=False,
    )
    orchestrator = Orchestrator(settings, llm=llm, profile=ProfileStore(settings))
    work = tmp_path / "run"
    work.mkdir()
    if drafts is None:
        drafts = [
            SectionDraft(
                id="overview",
                index=0,
                title="标题",
                start=0.0,
                end=600.0,
                markdown="# 标题\n\n一句话\n",
            )
        ]
    metrics = {
        "total": 0,
        "keep": 0,
        "drop": 0,
        "retry_exhausted": 0,
        "retry_rounds": 0,
        "unreviewed": 0,
        "review_modes": {},
        "retry_decisions": 0,
        "retry_successes": 0,
        "retry_success_rate": None,
        "manual_image_usefulness_required": False,
    }
    warning_list = warnings if warnings is not None else []
    _, _, report_path = orchestrator._finalize(
        work,
        {"title": "支付网关迁移评审会", "duration": 600.0},
        [SubtitleCue(0.0, 600.0, "开会")],
        [],
        drafts,
        [],
        [],
        [],
        metrics,
        warning_list,
        0.0,
        learner=learner,
    )
    return json.loads(report_path.read_text(encoding="utf-8"))


def _section_draft(draft_id: str, index: int, body: str) -> SectionDraft:
    return SectionDraft(
        id=draft_id,
        index=index,
        title=f"议题{index}",
        start=float(index * 300),
        end=float((index + 1) * 300),
        markdown=f"## 议题{index}        [0{index}:00]\n\n{body}\n",
    )


def test_report_records_the_meeting_scenario(tmp_path):
    data = _finalize_once(tmp_path, "meeting")
    assert data["scenario"] == "meeting"
    assert data["scenario_label"] == "会议纪要"


def test_meeting_writes_an_action_list(tmp_path):
    data = _finalize_once(tmp_path, "meeting")
    assert data["actions"] == 0
    assert data["files"]["actions"].endswith("actions.json")
    assert json.loads(open(data["files"]["actions"], encoding="utf-8").read())["scenario"] == "meeting"


def test_meeting_docx_is_not_named_after_a_lecture(tmp_path):
    data = _finalize_once(tmp_path, "meeting")
    assert "课堂笔记" not in data["note_docx_named"]
    assert data["note_docx_named"].endswith("支付网关迁移评审会.docx")


def test_course_report_still_says_course(tmp_path):
    data = _finalize_once(tmp_path, "course")
    assert data["scenario"] == "course"
    assert data["scenario_label"] == "课程笔记"
    # A lesson has no one to owe anybody anything, so there is no list at all.
    assert data["actions"] is None


def test_general_course_report_is_subject_neutral(tmp_path):
    drafts = [
        _section_draft("s1", 1, "**会踩的坑**\n- 把单位固定成本当成不变 → 产量增加会下降 → 先分清总额和单位额"),
        _section_draft("s2", 2, "**会踩的坑**\n- 高低点法按成本选点 → 应改按业务量选点 → 先挑最高最低业务量"),
    ]
    data = _finalize_once(tmp_path, "general", drafts=drafts)
    assert data["scenario"] == "general"
    assert data["scenario_label"] == "通用课程"
    assert data["actions"] is None
    assert data["note_mode"] == "sections"


def test_sectioned_meeting_merges_actions_into_note_and_json(tmp_path):
    drafts = [
        _section_draft("s1", 1, "**这一段认领了什么**\n- [ ] 灰度切流 — 张伟 — 12/20"),
        _section_draft("s2", 2, "**这一段认领了什么**\n这段没有认领。"),
    ]
    data = _finalize_once(tmp_path, "meeting", drafts=drafts)

    assert data["note_mode"] == "sections"
    assert data["actions"] == 1
    note = Path(data["files"]["note"]).read_text(encoding="utf-8")
    assert "## 待办" in note
    assert "灰度切流" in note
    actions = json.loads(Path(data["files"]["actions"]).read_text(encoding="utf-8"))["actions"]
    assert actions == [{"item": "灰度切流", "owner": "张伟", "due": "12/20"}]


def test_sectioned_meeting_dedupes_the_same_action_across_slices(tmp_path):
    drafts = [
        _section_draft("s1", 1, "- [ ] 回滚演练 — 李娜 — 周五"),
        _section_draft("s2", 2, "- [ ] 回滚演练 — 李娜 — 周五"),
    ]
    data = _finalize_once(tmp_path, "meeting", drafts=drafts)
    assert data["actions"] == 1


def test_sectioned_meeting_without_any_action_warns_instead_of_silent_zero(tmp_path):
    warnings: list[str] = []
    drafts = [
        _section_draft("s1", 1, "**这一段认领了什么**\n这段没有认领。"),
        _section_draft("s2", 2, "**这一段认领了什么**\n这段没有认领。"),
    ]
    data = _finalize_once(tmp_path, "meeting", drafts=drafts, warnings=warnings)

    assert data["actions"] == 0
    assert any("逐节生成" in message for message in warnings)
    note = Path(data["files"]["note"]).read_text(encoding="utf-8")
    assert "## 待办" not in note


def test_sectioned_course_does_not_collect_checkboxes(tmp_path):
    drafts = [
        _section_draft("s1", 1, "**试一试**\n- [ ] 自己写一个 server"),
    ]
    data = _finalize_once(tmp_path, "course", drafts=drafts)
    assert data["actions"] is None
    assert data["files"]["actions"] == ""


class _ReadyLLM:
    def available(self) -> bool:
        return True


def _pitfall_draft(draft_id: str, index: int, text: str) -> SectionDraft:
    return _section_draft(
        draft_id,
        index,
        f"**会踩的坑**\n{text}\n\n**试一试**\n基于本节改一次。",
    )


def test_long_course_aggregates_pitfalls_without_llm(tmp_path):
    drafts = [
        _pitfall_draft("s1", 1, "声明了变量却不用会编译失败。"),
        _pitfall_draft("s2", 2, "并发读写 map 会触发 fatal error。"),
    ]
    data = _finalize_once(tmp_path, "course", drafts=drafts, learner={})

    assert data["note_mode"] == "sections"
    closing = data["section_closing"]
    assert closing["pitfalls"] == 2
    # No model in this test: exercise generation is explicitly unavailable,
    # not a fake "generated" success.
    assert closing["exercise"] == "unavailable"
    note = Path(data["files"]["note"]).read_text(encoding="utf-8")
    assert "## 易错点" in note
    assert "声明了变量却不用" in note
    assert "fatal error" in note
    assert "来源：议题1 · 05:00" in note
    # Reader summary goes before the machine appendix.
    assert note.index("## 易错点") < note.index("## 自动质检与边界")


def test_long_course_dedupes_same_pitfall_across_slices(tmp_path):
    drafts = [
        _pitfall_draft("s1", 1, "append 可能复用底层数组，改了会影响原切片。"),
        _pitfall_draft("s2", 2, "append 可能复用底层数组，修改会影响原来的切片。"),
    ]
    data = _finalize_once(tmp_path, "course", drafts=drafts, learner={})
    assert data["section_closing"]["pitfalls"] == 1


def test_long_course_skips_pitfall_aggregation_when_summary_exists(tmp_path):
    drafts = [
        _section_draft("s1", 1, "## 易错点\n\n模型已经在稿子里汇总过。"),
    ]
    data = _finalize_once(tmp_path, "course", drafts=drafts, learner={})
    note = Path(data["files"]["note"]).read_text(encoding="utf-8")
    assert note.count("## 易错点") == 1
    assert data["section_closing"]["pitfalls"] == 0


def test_long_course_generates_cross_section_exercise(tmp_path, monkeypatch):
    class FakeTeacher:
        def __init__(self, *args, **kwargs):
            pass

        def synthesize_exercise(self, **kwargs):
            assert "append" in kwargs["material"]
            assert kwargs["scenario"].key == "course"
            return "## 练习\n\n只改一处：把 append 的结果接回新切片。\n"

    monkeypatch.setattr("classmate.orchestrator.Teacher", FakeTeacher)
    drafts = [_pitfall_draft("s1", 1, "append 复用底层数组。")]
    data = _finalize_once(tmp_path, "course", drafts=drafts, llm=_ReadyLLM(), learner={})

    assert data["section_closing"]["exercise"] == "generated"
    note = Path(data["files"]["note"]).read_text(encoding="utf-8")
    assert "## 练习" in note
    assert "append 的结果接回新切片" in note
    # Exactly one exercise heading even though the model emitted one itself.
    assert note.count("## 练习") == 1


def test_exercise_failure_does_not_fail_the_run(tmp_path, monkeypatch):
    class BrokenTeacher:
        def __init__(self, *args, **kwargs):
            pass

        def synthesize_exercise(self, **kwargs):
            raise RuntimeError("model timeout")

    monkeypatch.setattr("classmate.orchestrator.Teacher", BrokenTeacher)
    warnings: list[str] = []
    drafts = [_pitfall_draft("s1", 1, "某个真实的坑。")]
    data = _finalize_once(
        tmp_path, "course", drafts=drafts, warnings=warnings, llm=_ReadyLLM(), learner={}
    )

    assert data["status"] == "completed"
    assert data["section_closing"]["exercise"] == "failed"
    assert any("综合练习生成失败" in message for message in warnings)
    # Per-section 试一试 is still on disk.
    note = Path(data["files"]["note"]).read_text(encoding="utf-8")
    assert "试一试" in note


def test_meeting_sections_do_not_run_course_closing(tmp_path):
    drafts = [
        _section_draft("s1", 1, "**这一段认领了什么**\n- [ ] 灰度 — 张伟 — 周五"),
    ]
    data = _finalize_once(tmp_path, "meeting", drafts=drafts)
    assert data["section_closing"] is None
    assert "## 易错点" not in Path(data["files"]["note"]).read_text(encoding="utf-8")
