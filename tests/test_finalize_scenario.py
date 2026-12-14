"""The report must say which document shape produced the run.

Without this field a reader can only guess from the prose whether a `note.md`
came from a lecture, a meeting or a training session, and the UI cannot group
runs by type at all.
"""

import json

from classmate.config import Settings
from classmate.models import SectionDraft, SubtitleCue
from classmate.orchestrator import Orchestrator
from classmate.profile import ProfileStore


def _finalize_once(tmp_path, scenario: str):
    settings = Settings(
        data_dir=tmp_path / "data",
        note_scenario=scenario,
        render_figures=False,
        execute_code=False,
    )
    orchestrator = Orchestrator(settings, llm=None, profile=ProfileStore(settings))
    work = tmp_path / "run"
    work.mkdir()
    draft = SectionDraft(
        id="overview",
        index=0,
        title="标题",
        start=0.0,
        end=600.0,
        markdown="# 标题\n\n一句话\n",
    )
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
    _, _, report_path = orchestrator._finalize(
        work,
        {"title": "支付网关迁移评审会", "duration": 600.0},
        [SubtitleCue(0.0, 600.0, "开会")],
        [],
        [draft],
        [],
        [],
        [],
        metrics,
        [],
        0.0,
    )
    return json.loads(report_path.read_text(encoding="utf-8"))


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
