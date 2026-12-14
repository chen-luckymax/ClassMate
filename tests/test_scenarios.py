from __future__ import annotations

from classmate.note_supervisor import validate_compact_note
from classmate.scenarios import COURSE, MEETING, SCENARIOS, TRAINING, get_scenario, scenario_for
from classmate.config import Settings
from classmate.profile import DEFAULT_PROFILE


MEETING_NOTE = """# 支付网关迁移评审会

一句话：定下下季度把旧网关迁到新平台，分两步走，先回调后对账。

这次会因为旧网关在高峰期超时率上升而召开，目标是定下迁移窗口和负责人。

## 1. 迁移范围

讨论了什么：先迁支付回调，对账留到第二阶段，避免一次动太多。
结论：先迁回调，对账等回调稳定两周后再排。
谁负责 / 什么时候：张伟负责回调迁移，下月 15 日前完成。

## 2. 回滚方案

讨论了什么：保留旧网关双写两周，出问题直接切回。
结论：双写两周后再正式切流量。
谁负责 / 什么时候：李娜负责双写开关，时间待确认。

## 待办

- [ ] 回调迁移 — 张伟 — 下月 15 日
- [ ] 双写开关上线 — 李娜 — 待确认

## 风险与分歧

- 王强担心双写期间对账口径不一致，需要对账组同步确认。
"""

TRAINING_NOTE = """# Scion 工作台使用培训

一句话：学完能自己建工作区、认领任务、走完一次评审。

前提：需要一个已开通 Scion 权限的账号，并在本机装好命令行。

## 1. 创建工作区

做什么：把仓库拉到一个本地工作区里。

怎么做：
1. 打开工作台首页，点「新建工作区」。
2. 填仓库地址，选稀疏检出。
3. 点确认，等状态变成就绪。

做完会看到：工作区列表里多出一条，状态是就绪。

## 2. 认领任务

做什么：把一条 issue 认领到自己名下。

怎么做：
1. 进入 issue 列表，选一条未认领的。
2. 点认领，填预计完成时间。
3. 回到工作区，确认分支已创建。

做完会看到：issue 上显示你的名字，分支名带 issue 编号。

## 常见问题

- 认领时报权限不足 → 检查令牌是否勾了 issue 写权限 → 重新生成令牌再登录。
- 工作区一直显示同步中 → 检查网络代理 → 关掉代理后重试。

## 上手练习

十分钟内完成：新建一个工作区，认领一条 issue，提交一次空改动并创建评审。
标准：评审页能看到你的提交，且状态是待评审。
"""


def test_meeting_scenario_passes_without_code_or_exercises():
    report = validate_compact_note(MEETING_NOTE, [], DEFAULT_PROFILE, scenario=MEETING)
    assert report["verdict"] == "pass", report
    assert "go_example" not in report["checks"]
    assert report["checks"]["required_labels"] is True


def test_training_scenario_passes_without_go_code():
    report = validate_compact_note(TRAINING_NOTE, [], DEFAULT_PROFILE, scenario=TRAINING)
    assert report["verdict"] == "pass", report


def test_course_scenario_rejects_a_meeting_note():
    """The old validator would have demanded 易错/练习 from a meeting."""
    report = validate_compact_note(MEETING_NOTE, [], DEFAULT_PROFILE, scenario=COURSE)
    assert report["verdict"] == "revise"
    assert any("易错" in item or "练习" in item for item in report["issues"])


def test_meeting_note_is_not_judged_on_go_identifiers():
    note = MEETING_NOTE.replace(
        "## 待办",
        "## 待办\n\n会上提到 `Info(` 这个写法有问题，先记下。",
    )
    report = validate_compact_note(note, [], DEFAULT_PROFILE, scenario=MEETING)
    assert report["verdict"] == "pass", report


def test_unknown_scenario_falls_back_to_course():
    assert get_scenario("nonsense") is COURSE
    assert get_scenario(None) is COURSE
    assert get_scenario("") is COURSE
    assert get_scenario("MEETING") is MEETING


def test_scenario_for_reads_settings():
    settings = Settings(note_scenario="training")
    assert scenario_for(settings) is TRAINING
    assert scenario_for(Settings()) is COURSE


def test_all_scenarios_have_distinct_keys_and_prompts():
    keys = {item.key for item in SCENARIOS.values()}
    assert keys == {"course", "meeting", "training"}
    prompts = {item.system_prompt for item in SCENARIOS.values()}
    assert len(prompts) == 3
    for item in SCENARIOS.values():
        assert "{这节课在讲什么}" in item.system_prompt


def test_meeting_skips_lecture_only_checks():
    """A meeting cites outages nobody said aloud and has no 易错 section."""
    report = validate_compact_note(
        MEETING_NOTE,
        [],
        DEFAULT_PROFILE,
        transcript="今天开会讨论支付网关迁移的窗口和负责人",
        scenario=MEETING,
    )
    assert report["verdict"] == "pass", report
    assert "error_claims_grounded" not in report["checks"]
    assert "respects_learner_profile" not in report["checks"]
    assert not any("易错" in item for item in report["warnings"])


def test_meeting_note_with_go_code_is_rejected():
    """`wants_code=False` was declared but never read; a pasted example still ran."""
    note = MEETING_NOTE.replace(
        "## 待办",
        "## 待办\n\n```go\npackage main\n\nfunc main() {}\n```",
    )
    report = validate_compact_note(note, [], DEFAULT_PROFILE, scenario=MEETING)
    assert report["verdict"] == "revise"
    assert any("不该出现代码块" in item for item in report["issues"])
    assert "go_example" not in report["checks"]


def test_meeting_report_only_counts_checks_that_apply():
    report = validate_compact_note(MEETING_NOTE, [], DEFAULT_PROFILE, scenario=MEETING)
    assert "code_compact" not in report["checks"]
    assert len(report["checks"]) == 6


def test_training_report_only_counts_checks_that_apply():
    report = validate_compact_note(TRAINING_NOTE, [], DEFAULT_PROFILE, scenario=TRAINING)
    assert "go_example" not in report["checks"]
    # Six shared checks plus the learner reference, which training does use.
    assert len(report["checks"]) == 7


def test_course_note_with_code_still_gets_code_checks():
    report = validate_compact_note(
        "# 标题\n\n## 一\n\n## 二\n\n## 三\n\n易错 练习\n\n```go\npackage main\n\nfunc main() {}\n```",
        [],
        DEFAULT_PROFILE,
        scenario=COURSE,
    )
    assert "go_example" in report["checks"]
    assert "code_compact" in report["checks"]
    report = validate_compact_note(
        "# 标题\n\n## 一\n\n## 二\n\n## 三\n\n易错 练习",
        [],
        DEFAULT_PROFILE,
        transcript="老师讲了 if 和 for",
        scenario=COURSE,
    )
    assert "error_claims_grounded" in report["checks"]
    assert "respects_learner_profile" in report["checks"]
    assert len(report["checks"]) == 10


def test_supervisor_drops_style_context_for_a_meeting(monkeypatch):
    from classmate import note_supervisor
    from classmate.models import SectionDraft

    seen: list[str] = []

    class FakeTeacher:
        def generate_compact(self, **kwargs):
            seen.append(kwargs.get("style_context", "missing"))
            return SectionDraft(
                id="overview",
                index=0,
                title="评审会",
                start=0.0,
                end=600.0,
                markdown=MEETING_NOTE,
            )

    monkeypatch.setattr(note_supervisor, "scenario_for", lambda settings: MEETING)
    supervisor = note_supervisor.NoteSupervisor(Settings(note_scenario="meeting"), FakeTeacher())
    supervisor.generate(
        video_title="支付网关迁移评审会",
        duration=600.0,
        sections=[],
        approved_frames=[],
        learner={"known_languages": ["Go"]},
        style_context="【长期规则】先给能跑的例子，再解释为什么。",
    )
    assert seen, "teacher was never called"
    assert all(value == "" for value in seen)


def test_live_meeting_drops_learner_and_style(tmp_path, monkeypatch):
    from classmate import live

    monkeypatch.setattr(live, "collect_chunks", lambda out: "开会讨论支付网关迁移。" * 30)
    monkeypatch.setattr(live, "transcript_seconds", lambda out: 600.0)
    recorded: dict[str, object] = {}

    class FakeClient:
        spent_cny = 0.0

        def chat(self, messages, **kwargs):
            recorded["messages"] = messages
            return MEETING_NOTE

        def close(self):
            return None

    settings = Settings(
        data_dir=tmp_path / "data",
        note_scenario="meeting",
        render_figures=False,
    )
    result = live.build_note(
        out_dir=tmp_path / "live",
        settings=settings,
        subject="评审会",
        client=FakeClient(),
        export_docx=False,
        learner={"known_languages": ["Go"], "level": "入门"},
        style_context="【长期规则】先给能跑的例子，再解释为什么。",
    )
    assert result["ok"] is True
    messages = recorded["messages"]
    user_turn = messages[1]["content"]
    assert "先给能跑的例子" not in user_turn
    assert "已会语言" not in user_turn
    assert "会议" in messages[0]["content"]


def test_empty_profile_is_not_printed_as_braces():
    from classmate.prompts import compact_teacher_user_prompt

    prompt = compact_teacher_user_prompt(
        video_title="评审会",
        duration=600.0,
        learner={},
        sections=[],
        approved_frames=[],
        closing_line="请只输出最终会议纪要。",
    )
    assert "{}" not in prompt
    assert "本次不注入学习画像" in prompt


def test_every_scenario_has_a_per_section_skeleton():
    for item in SCENARIOS.values():
        assert "{节标题}" in item.section_system_prompt
        assert "[{时间戳 MM:SS}]" in item.section_system_prompt
        assert item.section_headings, item.key


def test_course_skeleton_keeps_the_lecture_shape():
    for label in ("这一节解决什么问题", "先跑起来", "逐行拆解", "会踩的坑", "试一试"):
        assert label in COURSE.section_system_prompt
        assert label in COURSE.section_headings
    assert "{学生会语言}" in COURSE.section_system_prompt
    assert COURSE.section_comparison is True


def test_meeting_skeleton_is_not_a_lecture():
    prompt = MEETING.section_system_prompt
    assert "这段在说什么" in prompt
    for banned in ("先跑起来", "逐行拆解", "试一试", "go-change", "{学生会语言}"):
        assert banned not in prompt
    assert MEETING.section_comparison is False


def test_training_skeleton_is_not_a_lecture():
    prompt = TRAINING.section_system_prompt
    assert "怎么做" in prompt
    for banned in ("先跑起来", "会踩的坑", "试一试", "go-change", "{学生会语言}"):
        assert banned not in prompt
    assert TRAINING.section_comparison is False


def test_scenario_refuses_an_empty_section_prompt():
    import pytest

    from classmate.scenarios import NoteScenario

    with pytest.raises(ValueError):
        NoteScenario(
            key="x",
            label="x",
            system_prompt="{这节课在讲什么}",
            required_labels=(),
            min_sections=1,
            min_chars=1,
            max_chars=10,
            wants_code=False,
        )

