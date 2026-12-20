"""P6-D today page: neutral address fallback, zero-progress copy, empty state."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from classmate.config import Settings
from classmate.core import Database
from classmate.library import get_today


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _settings(tmp_path: Path) -> Settings:
    return Settings(root=tmp_path, data_dir=tmp_path / "data")


def _seed_run(settings: Settings, run_id: str, duration: float, position: float, title: str) -> None:
    folder = Path(settings.data_dir) / "videos" / run_id
    _write(folder / "timeline.json", {"title": title, "duration": duration, "sections": []})
    _write(folder / "run.json", {"status": "completed"})
    _write(folder / "note.md", "# 笔记\n")
    _write(folder / "ui_state.json", {"t": position, "updated_at": "2026-12-19T10:00:00", "source": "ui", "playing": False})


def _db_with_profile(tmp_path: Path, profile: dict[str, object]) -> tuple[Settings, Database]:
    settings = _settings(tmp_path)
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO learner_profile (id, data_json, updated_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data_json=excluded.data_json",
            (json.dumps(profile, ensure_ascii=False), "2026-12-19T10:00:00"),
        )
    return settings, db


def test_profile_name_prefers_name_then_nickname_then_empty(tmp_path: Path):
    settings, db = _db_with_profile(tmp_path, {"name": "阿岚", "nickname": "小岚"})
    assert get_today(settings, db)["greeting"]["name"] == "阿岚"

    with db.transaction() as conn:
        conn.execute(
            "UPDATE learner_profile SET data_json = ? WHERE id = 1",
            (json.dumps({"nickname": "小岚"}, ensure_ascii=False),),
        )
    assert get_today(settings, db)["greeting"]["name"] == "小岚"

    with db.transaction() as conn:
        conn.execute(
            "UPDATE learner_profile SET data_json = ? WHERE id = 1",
            (json.dumps({"name": "", "nickname": ""}, ensure_ascii=False),),
        )
    assert get_today(settings, db)["greeting"]["name"] == ""


def test_empty_state_fields_are_neutral(tmp_path: Path):
    settings = _settings(tmp_path)
    today = get_today(settings)
    assert today["continue"] is None
    assert today["courses"] == []
    assert len(today["plan"]) == 3
    assert today["greeting"]["name"] == ""
    assert "同学" not in today["greeting"]["subtitle"]
    json.dumps(today, allow_nan=False)


def test_zero_progress_payload_has_no_remaining_copy(tmp_path: Path):
    settings = _settings(tmp_path)
    _seed_run(settings, "run_zero", duration=267.0, position=0.0, title="还没开始的一节")
    today = get_today(settings)
    continue_item = today["continue"]
    assert continue_item is not None
    assert continue_item["progress"] == pytest.approx(0.0)
    assert continue_item["position"] == pytest.approx(0.0)
    assert continue_item["duration"] == pytest.approx(267.0)
    # Frontend renders "还没开始 · 约 4 分 27 秒"; the payload must not
    # carry a contradictory "已学 · 还剩" wording.
    assert "已学" not in json.dumps(continue_item, ensure_ascii=False)
    json.dumps(today, allow_nan=False)


def test_partial_progress_payload_reports_remaining(tmp_path: Path):
    settings = _settings(tmp_path)
    _seed_run(settings, "run_partial", duration=200.0, position=50.0, title="听了一半")
    today = get_today(settings)
    continue_item = today["continue"]
    assert continue_item is not None
    assert continue_item["progress"] == pytest.approx(0.25)
    assert continue_item["position"] == pytest.approx(50.0)
    assert continue_item["duration"] == pytest.approx(200.0)
    json.dumps(today, allow_nan=False)

def test_greeting_subtitle_does_not_repeat_long_course_name(tmp_path: Path):
    settings = _settings(tmp_path)
    title = "8小时带你快速入门Go语言 p17 17.结构体tag"
    _seed_run(settings, "speed_p17_2", duration=267.0, position=0.0, title=title)
    today = get_today(settings)
    assert today["continue"] is not None
    assert today["continue"]["display_title"] == "17. 结构体tag"
    subtitle = today["greeting"]["subtitle"]
    assert "8小时带你快速入门Go语言" not in subtitle
    assert "p17" not in subtitle
