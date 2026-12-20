"""B1 legacy import + library read-service tests."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from classmate.config import Settings
from classmate.core import ClassMateError, Database, NotFoundError, ValidationError
from classmate.legacy_import import import_legacy_data
from classmate.library import get_note, get_preferences, get_today, list_courses, patch_preferences


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def workspace(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    _write(
        tmp_path / "learner.json",
        {
            "name": "阿岚",
            "learned_concepts": ["Go 结构体", "切片"],
            "pitfalls_hit": [{"error": "wrong_output", "cause": "忘了 omitempty", "date": "2026-12-16"}],
            "style": "口语化",
        },
    )
    _write(data / "pet_review.json", {"version": 1, "mastered": {"q1": "2026-12-15"}, "reminded": {}})
    _write(
        data / "pet_focus_log.json",
        {
            "version": 1,
            "events": [
                {"kind": "focus", "planned_seconds": 1500, "elapsed_seconds": 1500, "minutes": 25.0, "completed": True, "finished_at": "2026-12-17T10:25:00", "date": "2026-12-17"}
            ],
        },
    )
    _write(data / "pet_ui.json", {"size": 136, "dnd": False, "sound": True, "reduced_motion": False, "pos": {"x": 1, "y": 2}})
    run = data / "videos" / "run_demo"
    _write(
        run / "timeline.json",
        {
            "run_id": "run_demo",
            "title": "Go 入门 p17 结构体 tag",
            "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
            "bvid": "BV14Cetz4E43",
            "video_id": "BV14Cetz4E43_p17",
            "duration": 200.0,
            "sections": [{"id": "section_001", "title": "结构体", "start": 0.0, "end": 200.0}],
        },
    )
    _write(run / "run.json", {"run_id": "run_demo", "status": "completed"})
    _write(run / "note.md", "# 结构体 tag\n\n- 关键点\n")
    _write(run / "ui_state.json", {"t": 50.0, "updated_at": "2026-12-17T11:00:00", "source": "ui", "playing": False})
    db = Database(data / "classmate.db")
    return settings, db


def test_import_is_idempotent_and_reads_old_files(workspace):
    settings, db = workspace
    report = import_legacy_data(db, settings)
    assert report["ok"] and report["unchanged"] is False
    assert report["imported"]["learner_profile"] == 1
    assert report["imported"]["notes"] == 1
    assert report["imported"]["focus_sessions"] == 1
    assert report["imported"]["review_items"] == 1
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM concepts").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM pitfalls").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
        counts_before = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("sources", "media", "courses", "course_episodes", "notes", "review_items", "focus_sessions")]

    again = import_legacy_data(db, settings)
    assert again["unchanged"] is True
    with db.read() as conn:
        counts_after = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("sources", "media", "courses", "course_episodes", "notes", "review_items", "focus_sessions")]
    assert counts_after == counts_before

    # A legacy file change re-runs the import without duplicating rows.
    _write(settings.root / "learner.json", {"name": "阿岚", "learned_concepts": ["Go 结构体"], "pitfalls_hit": []})
    changed = import_legacy_data(db, settings)
    assert changed["unchanged"] is False
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1


def test_today_aggregates_real_data(workspace):
    settings, db = workspace
    import_legacy_data(db, settings)
    today = get_today(settings, db)
    assert today["greeting"]["name"] == "阿岚"
    assert today["continue"]["run_id"] == "run_demo"
    assert today["continue"]["progress"] == pytest.approx(0.25)
    assert today["continue"]["display_title"] == "结构体 tag"
    assert today["continue"]["title"] == "Go 入门 p17 结构体 tag"
    assert len(today["plan"]) == 3
    assert len(today["courses"]) == 1
    assert today["courses"][0]["episode_count"] == 1
    assert today["courses"][0]["latest_display_title"] == "结构体 tag"
    assert today["pet"]["message"]


def test_today_empty_is_valid(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    today = get_today(settings)
    assert today["continue"] is None
    assert today["courses"] == []
    assert len(today["plan"]) == 3
    assert today["greeting"]["name"] == ""


def test_note_read_and_key_validation(workspace):
    settings, db = workspace
    import_legacy_data(db, settings)
    note = get_note(settings, db, "run_demo")
    assert "结构体 tag" in note["markdown"]
    assert note["media_id"] == note["run_id"] == "run_demo"
    assert note["sections"][0]["id"] == "section_001"
    with pytest.raises(NotFoundError):
        get_note(settings, db, "missing_run")
    for bad in ("..", "../x", "a/b", "", "x" * 200):
        with pytest.raises(ValidationError):
            get_note(settings, db, bad)


def test_preferences_file_fallback_patch_and_validation(workspace):
    settings, db = workspace
    import_legacy_data(db, settings)
    prefs = get_preferences(settings, db)
    assert prefs["size"] == 136 and prefs["sound"] is True
    assert prefs["auto_ingest_policy"] == "whitelist_auto"
    assert "pet_review_state" not in prefs

    updated = patch_preferences(settings, db, {"dnd": True, "size": 150, "auto_ingest_policy": "ask", "auto_ingest_whitelist": ["Bilibili.com", "bilibili.com"]})
    assert updated["dnd"] is True and updated["size"] == 150
    assert updated["auto_ingest_policy"] == "ask"
    assert updated["auto_ingest_whitelist"] == ["bilibili.com"]
    ui = json.loads((settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert ui["dnd"] is True and ui["size"] == 150
    assert ui["sound"] is True and ui["pos"] == {"x": 1, "y": 2}
    assert "auto_ingest_policy" not in ui
    command = json.loads((settings.data_dir / "desktop_command.json").read_text(encoding="utf-8"))
    assert command["action"] == "apply_prefs"
    assert command["prefs"] == {"dnd": True, "size": 150}
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='preferences.updated'").fetchone()[0] == 1

    for bad in ({"dnd": "yes"}, {"size": 10}, {"auto_ingest_policy": "always"}, {"unknown_key": 1}, {}):
        with pytest.raises(ValidationError):
            patch_preferences(settings, db, bad)


def test_preferences_file_failure_rolls_back_db(workspace, monkeypatch):
    settings, db = workspace
    import classmate.library.service as service

    def fail_write(*args, **kwargs):
        raise TimeoutError("pet_ui locked")

    monkeypatch.setattr(service, "pet_ui_edit", fail_write)
    with pytest.raises(ClassMateError) as exc:
        patch_preferences(settings, db, {"dnd": True})
    assert exc.value.status_code == 503
    assert get_preferences(settings, db)["dnd"] is False
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='preferences.updated'").fetchone()[0] == 0


def test_list_courses_groups_episodes(workspace):
    settings, db = workspace
    import_legacy_data(db, settings)
    courses = list_courses(settings, db)
    assert courses and courses[0]["episodes"][0]["run_id"] == "run_demo"
    episode = courses[0]["episodes"][0]
    assert episode["display_title"] == "结构体 tag"
    assert episode["title"] == "Go 入门 p17 结构体 tag"
    assert courses[0]["latest_display_title"] == "结构体 tag"


def test_focus_import_filters_incomplete_and_rounds_minutes(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    today = datetime.now().date().isoformat()
    tomorrow = (datetime.now().date() + timedelta(days=1)).isoformat()
    _write(
        settings.data_dir / "pet_focus_log.json",
        {
            "version": 1,
            "events": [
                {"kind": "focus", "elapsed_seconds": 90, "completed": True, "finished_at": f"{today}T09:00:00"},
                {"kind": "focus", "elapsed_seconds": 90, "completed": True, "finished_at": f"{today}T09:00:00"},
                {"kind": "focus", "elapsed_seconds": 30, "completed": True, "finished_at": f"{today}T09:05:00"},
                {"kind": "focus", "elapsed_seconds": 600, "completed": False, "finished_at": f"{today}T09:15:00"},
                {"kind": "focus", "elapsed_seconds": 600, "completed": True, "cancelled": True, "finished_at": f"{today}T09:25:00"},
                {"kind": "focus", "elapsed_seconds": 120, "completed": True, "finished_at": f"{tomorrow}T09:00:00"},
                {"kind": "focus", "elapsed_seconds": 29, "completed": True, "finished_at": f"{today}T09:30:00"},
            ],
        },
    )
    db = Database(settings.data_dir / "classmate.db")
    report = import_legacy_data(db, settings)
    # 7 events, 1 duplicate ignored -> 6 real inserts.
    assert report["imported"]["focus_sessions"] == 6
    stats = get_today(settings, db)["stats"]
    # 90s -> 2min, 30s -> 1min, 29s -> 0min; incomplete/cancelled/future excluded.
    assert stats["focus_minutes_today"] == 3.0
    assert stats["streak_days"] == 1
    with db.read() as conn:
        labels = dict(conn.execute("SELECT label, COUNT(*) FROM focus_sessions GROUP BY label").fetchall())
        assert labels["focus"] == 4
        assert labels["focus_incomplete"] == 2
        minutes = conn.execute(
            "SELECT minutes FROM focus_sessions WHERE finished_at = ?",
            (f"{today}T09:00:00",),
        ).fetchone()[0]
        assert minutes == 2


def test_stats_ignores_future_focus_dates(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    today = datetime.now().date()
    yesterday = (today - timedelta(days=1)).isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    _write(
        settings.data_dir / "pet_focus_log.json",
        {"events": [
            {"kind": "focus", "elapsed_seconds": 600, "completed": True, "finished_at": f"{yesterday}T10:00:00"},
            {"kind": "focus", "elapsed_seconds": 600, "completed": True, "finished_at": f"{tomorrow}T10:00:00"},
        ]},
    )
    db = Database(settings.data_dir / "classmate.db")
    import_legacy_data(db, settings)
    stats = get_today(settings, db)["stats"]
    assert stats["focus_minutes_today"] == 0.0
    assert stats["streak_days"] == 1


def test_bad_field_types_skip_with_warnings_and_good_data_imports(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    today = datetime.now().date().isoformat()
    _write(
        tmp_path / "learner.json",
        {
            "name": "容错",
            "learned_concepts": 3,
            "pitfalls_hit": [
                {"error": "wrong_output", "cause": "ok", "date": "2026-12-16"},
                {"error": 123, "cause": "bad error type"},
                {"error": "bad_date", "cause": "x", "date": 123},
            ],
        },
    )
    _write(
        data / "pet_review.json",
        {
            "items": [
                {"exercise_key": "good_item", "question": "Q", "answer": "A", "interval_days": 2, "ease": 2.3, "last_result": "wrong"},
                {"exercise_key": "bad_interval", "question": "Q", "interval_days": "N/A"},
                {"exercise_key": 123, "question": "bad key"},
            ],
            "mastered": {"m_good": "2026-12-15", "m_bad": 123},
        },
    )
    _write(
        data / "pet_focus_log.json",
        {"events": [
            {"kind": "focus", "elapsed_seconds": 600, "completed": True, "finished_at": f"{today}T10:00:00"},
            {"kind": "focus", "elapsed_seconds": "N/A", "completed": True, "finished_at": f"{today}T10:10:00"},
            "not-an-event",
        ]},
    )
    good = data / "videos" / "good_run"
    _write(good / "timeline.json", {"title": "好课", "bvid": "BVGOOD", "duration": 30, "sections": []})
    _write(good / "run.json", {"status": "completed"})
    _write(good / "note.md", "# 好笔记\n")
    bad = data / "videos" / "bad_run"
    _write(bad / "timeline.json", {"title": "坏课", "duration": "N/A", "sections": []})
    _write(bad / "run.json", {"status": "completed"})

    db = Database(data / "classmate.db")
    report = import_legacy_data(db, settings)
    assert report["ok"] is True and report["warnings"]
    assert report["imported"]["focus_sessions"] == 1
    assert report["imported"]["notes"] == 1
    with db.read() as conn:
        profile = json.loads(conn.execute("SELECT data_json FROM learner_profile WHERE id=1").fetchone()[0])
        assert profile["name"] == "容错" and profile["learned_concepts"] == []
        assert conn.execute("SELECT COUNT(*) FROM pitfalls").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM review_items").fetchone()[0] == 2
        keys = {r[0] for r in conn.execute("SELECT media_key FROM media")}
        assert keys == {"good_run"}
        assert conn.execute("SELECT COUNT(*) FROM focus_sessions").fetchone()[0] == 1
    assert import_legacy_data(db, settings)["unchanged"] is True


def test_review_mastered_removal_and_item_updates(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    _write(
        data / "pet_review.json",
        {
            "items": [{"exercise_key": "q1", "question": "Q1", "answer": "A1", "interval_days": 3, "ease": 2.2, "last_result": "wrong"}],
            "mastered": {"q1": "2026-12-15", "q2": "2026-12-16"},
        },
    )
    db = Database(data / "classmate.db")
    import_legacy_data(db, settings)
    with db.read() as conn:
        rows = {r["item_key"]: dict(r) for r in conn.execute("SELECT * FROM review_items")}
    assert rows["q1"]["last_result"] == "mastered"
    assert rows["q2"]["last_result"] == "mastered"

    _write(
        data / "pet_review.json",
        {
            "items": [{"exercise_key": "q1", "question": "Q1", "answer": "A1", "interval_days": 7, "ease": 2.9, "last_result": "wrong"}],
            "mastered": {},
        },
    )
    changed = import_legacy_data(db, settings)
    assert changed["unchanged"] is False
    with db.read() as conn:
        rows = {r["item_key"]: dict(r) for r in conn.execute("SELECT * FROM review_items")}
    assert rows["q1"]["last_result"] == "wrong"
    assert rows["q1"]["interval_days"] == 7.0
    assert rows["q1"]["ease"] == 2.9
    assert rows["q2"]["last_result"] == "wrong"
    assert get_today(settings, db)["stats"]["due_review_count"] == 2


def test_learner_hash_scope_preserves_other_sources(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    _write(
        tmp_path / "learner.json",
        {"name": "阿岚", "learned_concepts": ["Go 结构体"], "pitfalls_hit": [{"error": "old_error", "cause": "old", "date": "2026-12-16"}]},
    )
    run = data / "videos" / "run_demo"
    _write(run / "timeline.json", {"title": "课 p1", "duration": 10, "bvid": "BVTEST", "sections": []})
    _write(run / "run.json", {"status": "completed"})
    _write(run / "note.md", "# v1\n")
    db = Database(data / "classmate.db")
    import_legacy_data(db, settings)
    with db.transaction() as conn:
        conn.execute("UPDATE learner_profile SET data_json = ? WHERE id = 1", (json.dumps({"name": "其他来源改名"}),))
        conn.execute("INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at) VALUES ('其他概念', 'learning', 0.4, 2, '2026-12-16', '2026-12-16')")
        conn.execute("INSERT INTO pitfalls (error, cause, concept, hit_count, first_at, last_at) VALUES ('other_error', 'other', '', 1, '2026-12-16', '2026-12-16')")

    # Only a video changes: learner.json must not overwrite DB profile/concepts/pitfalls.
    _write(run / "note.md", "# v2\n")
    video_only = import_legacy_data(db, settings)
    assert video_only["unchanged"] is False
    assert video_only["imported"]["learner_profile"] == 0
    with db.read() as conn:
        assert json.loads(conn.execute("SELECT data_json FROM learner_profile WHERE id=1").fetchone()[0])["name"] == "其他来源改名"
        names = {r[0] for r in conn.execute("SELECT name FROM concepts")}
        assert names == {"Go 结构体", "其他概念"}
        assert conn.execute("SELECT COUNT(*) FROM pitfalls").fetchone()[0] == 2

    # Actual learner change rebuilds only legacy-owned rows.
    _write(tmp_path / "learner.json", {"name": "阿岚2", "learned_concepts": ["新概念"], "pitfalls_hit": [{"error": "new_error", "cause": "new", "date": "2026-12-17"}]})
    learner_changed = import_legacy_data(db, settings)
    assert learner_changed["unchanged"] is False
    with db.read() as conn:
        assert json.loads(conn.execute("SELECT data_json FROM learner_profile WHERE id=1").fetchone()[0])["name"] == "阿岚2"
        names = {r[0] for r in conn.execute("SELECT name FROM concepts")}
        assert names == {"新概念", "其他概念"}
        errors = {r[0] for r in conn.execute("SELECT error FROM pitfalls")}
        assert errors == {"new_error", "other_error"}


def test_list_courses_completed_count_uses_progress(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    for page, t in ((1, 99.5), (2, 10.0)):
        run = data / "videos" / f"run_p{page}"
        _write(run / "timeline.json", {
            "title": f"进度课 p{page} 小节",
            "bvid": "BVPROGRESS",
            "source_url": f"https://www.bilibili.com/video/BVPROGRESS?p={page}",
            "duration": 100.0,
            "sections": [],
        })
        _write(run / "run.json", {"status": "completed"})
        _write(run / "ui_state.json", {"t": t, "updated_at": "2026-12-17T11:00:00", "source": "ui", "playing": False})
    courses = list_courses(settings)
    assert len(courses) == 1
    course = courses[0]
    assert course["episode_count"] == 2
    assert course["completed_count"] == 1
    by_run = {ep["run_id"]: ep["progress"] for ep in course["episodes"]}
    assert by_run == {"run_p1": pytest.approx(0.995), "run_p2": pytest.approx(0.1)}


def test_video_folder_rename_updates_hash_and_prunes_old_rows(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    run = data / "videos" / "runA"
    _write(run / "timeline.json", {"title": "改名课", "bvid": "BVRENAME", "duration": 10, "sections": []})
    _write(run / "run.json", {"status": "completed"})
    _write(run / "note.md", "# 笔记\n")
    db = Database(data / "classmate.db")
    first = import_legacy_data(db, settings)
    assert first["unchanged"] is False
    with db.read() as conn:
        old_media = conn.execute("SELECT id FROM media WHERE media_key='runA'").fetchone()[0]
        old_note = conn.execute("SELECT id FROM notes WHERE run_id='runA'").fetchone()[0]

    run.rename(data / "videos" / "runB")
    second = import_legacy_data(db, settings)
    assert second["unchanged"] is False
    with db.read() as conn:
        media_keys = {r[0] for r in conn.execute("SELECT media_key FROM media")}
        assert media_keys == {"runB"}
        assert conn.execute("SELECT COUNT(*) FROM media WHERE id=?", (old_media,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM notes WHERE id=?", (old_note,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM notes WHERE run_id='runB'").fetchone()[0] == 1
    assert import_legacy_data(db, settings)["unchanged"] is True


def test_ensure_db_migrates_existing_old_database(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db_path = settings.data_dir / "classmate.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE videos (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    today = get_today(settings)
    assert today["greeting"]["name"] == ""
    with sqlite3.connect(db_path) as check:
        assert check.execute("PRAGMA user_version").fetchone()[0] == Database.supported_version()
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"learner_profile", "focus_sessions", "review_items", "events"} <= tables


def test_note_handles_bad_sections_and_encoding(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    work = settings.data_dir / "videos" / "bad_note"
    work.mkdir(parents=True)
    (work / "note.md").write_bytes(b"\xff\xfe# bad encoding\n")
    _write(work / "timeline.json", {
        "title": "坏笔记",
        "sections": [
            {"id": "s1", "title": "ok", "start": 0, "end": 10},
            {"id": "s2", "title": "bad", "start": "N/A", "end": 20},
            "not-a-section",
        ],
    })
    _write(work / "run.json", {"status": "completed"})
    note = get_note(settings, None, "bad_note")
    assert "bad encoding" in note["markdown"]
    assert [s["id"] for s in note["sections"]] == ["s1"]
    # A non-object timeline should not 500 either; falls back to one 本课内容 entry.
    _write(work / "timeline.json", [])
    note2 = get_note(settings, None, "bad_note")
    assert len(note2["sections"]) == 1
    assert note2["sections"][0]["title"] == "本课内容"
    assert note2["sections"][0]["markdown"] == note2["markdown"]
def test_focus_reimports_once_when_importer_version_changes(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    today = datetime.now().date().isoformat()
    _write(
        settings.data_dir / "pet_focus_log.json",
        {"events": [
            {"kind": "focus", "elapsed_seconds": 600, "completed": True, "finished_at": f"{today}T09:00:00"},
            {"kind": "focus", "elapsed_seconds": 600, "completed": False, "finished_at": f"{today}T10:00:00"},
        ]},
    )
    db = Database(settings.data_dir / "classmate.db")
    import_legacy_data(db, settings)
    # Simulate rows imported by an older importer whose summaries lack the version.
    with db.transaction() as conn:
        conn.execute("UPDATE focus_sessions SET label='focus' WHERE label='focus_incomplete'")
        for name in ("bundle", "pet_focus_log.json"):
            row = conn.execute(
                "SELECT summary_json FROM legacy_imports WHERE source_name = ?", (name,)
            ).fetchone()
            summary = json.loads(row["summary_json"])
            summary.pop("importer_version", None)
            conn.execute(
                "UPDATE legacy_imports SET summary_json = ? WHERE source_name = ?",
                (json.dumps(summary), name),
            )
    report = import_legacy_data(db, settings)
    assert report["unchanged"] is False
    with db.read() as conn:
        labels = dict(conn.execute("SELECT label, COUNT(*) FROM focus_sessions GROUP BY label").fetchall())
    assert labels == {"focus": 1, "focus_incomplete": 1}
    assert import_legacy_data(db, settings)["unchanged"] is True


def test_preferences_committed_failure_restores_pet_ui_file(workspace, monkeypatch):
    from contextlib import contextmanager

    settings, db = workspace
    ui_path = settings.data_dir / "pet_ui.json"
    before = ui_path.read_bytes()

    @contextmanager
    def failing_commit():
        conn = db.connect()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            finally:
                conn.close()
            raise
        conn.execute("ROLLBACK")
        conn.close()
        raise sqlite3.OperationalError("simulated commit failure")

    monkeypatch.setattr(db, "transaction", failing_commit)
    with pytest.raises(sqlite3.OperationalError):
        patch_preferences(settings, db, {"dnd": True})
    assert ui_path.read_bytes() == before
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='preferences.updated'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM learner_prefs WHERE key='dnd'").fetchone()[0] == 0


def test_audit_focus_huge_elapsed_is_skipped_without_losing_valid_event(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    today = datetime.now().date().isoformat()
    _write(
        settings.data_dir / "pet_focus_log.json",
        {"events": [
            {"kind": "focus", "elapsed_seconds": 1e12, "completed": True, "finished_at": f"{today}T08:00:00"},
            {"kind": "focus", "minutes": 1e20, "completed": True, "finished_at": f"{today}T08:30:00"},
            {"kind": "focus", "elapsed_seconds": 600, "completed": True, "finished_at": f"{today}T09:00:00"},
        ]},
    )
    db = Database(settings.data_dir / "classmate.db")
    report = import_legacy_data(db, settings)
    assert report["ok"] is True
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM focus_sessions").fetchone()[0] == 1
    assert any("字段异常" in w or "跳过" in w for w in report["warnings"])


def test_audit_child_importers_reimport_when_importer_version_changes(workspace, monkeypatch):
    import classmate.legacy_import as legacy_import

    settings, db = workspace
    first = import_legacy_data(db, settings)
    assert first["ok"] and not first.get("degraded")
    monkeypatch.setattr(legacy_import, "_IMPORTER_VERSION", legacy_import._IMPORTER_VERSION + 1)
    second = import_legacy_data(db, settings)
    assert second["unchanged"] is False
    with db.read() as conn:
        for name in ("learner.json", "pet_review.json", "pet_focus_log.json", "videos"):
            row = conn.execute(
                "SELECT summary_json FROM legacy_imports WHERE source_name = ?", (name,)
            ).fetchone()
            assert json.loads(row["summary_json"]).get("importer_version") == legacy_import._IMPORTER_VERSION, name


def test_audit_deleted_videos_dir_prunes_owned_rows(tmp_path: Path):
    import shutil

    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    run = settings.data_dir / "videos" / "runGone"
    _write(run / "timeline.json", {"title": "会被删掉的课", "bvid": "BVGONE", "duration": 10, "sections": []})
    _write(run / "run.json", {"status": "completed"})
    _write(run / "note.md", "# 笔记\n")
    db = Database(settings.data_dir / "classmate.db")
    assert import_legacy_data(db, settings)["ok"]
    shutil.rmtree(settings.data_dir / "videos")
    report = import_legacy_data(db, settings)
    assert report["unchanged"] is False
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 0


def test_audit_failed_source_blocks_bundle_marker_and_retries(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    focus = settings.data_dir / "pet_focus_log.json"
    _write(focus, {"events": "not-a-list"})
    db = Database(settings.data_dir / "classmate.db")
    first = import_legacy_data(db, settings)
    assert first.get("degraded") is True and first.get("failures")
    with db.read() as conn:
        row = conn.execute("SELECT COUNT(*) FROM legacy_imports WHERE source_name='bundle'").fetchone()
        assert row[0] == 0
    _write(focus, {"events": [{"kind": "focus", "elapsed_seconds": 60, "finished_at": "2026-12-17T09:00:00"}]})
    second = import_legacy_data(db, settings)
    assert not second.get("degraded")
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM legacy_imports WHERE source_name='bundle'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM focus_sessions").fetchone()[0] == 1


def test_audit_page_num_handles_huge_digit_strings():
    from classmate.legacy_import import _page_num

    assert _page_num("https://www.bilibili.com/video/BV1?p=" + "9" * 5000, "", "") == 0
    assert _page_num("https://www.bilibili.com/video/BV1?p=17", "", "") == 17


def test_audit_get_note_rejects_path_escape(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    videos = settings.data_dir / "videos"
    videos.mkdir(parents=True)
    with pytest.raises(ValidationError):
        get_note(settings, None, "../outside")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "note.md").write_text("# secret\n", encoding="utf-8")
    link = videos / "run_link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink not permitted on this host")
    with pytest.raises(NotFoundError):
        get_note(settings, None, "run_link")


def test_audit_non_finite_timeline_duration_is_sanitized(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    run = settings.data_dir / "videos" / "runInf"
    run.mkdir(parents=True)
    (run / "timeline.json").write_text('{"title": "坏时长", "duration": 1e309, "sections": []}', encoding="utf-8")
    _write(run / "run.json", {"status": "completed"})
    _write(run / "note.md", "# 笔记\n")
    _write(run / "ui_state.json", {"t": 10.0})
    today = get_today(settings)
    assert today["continue"] is not None
    assert today["continue"]["duration"] == 0.0
    assert today["continue"]["progress"] == 0.0
    json.dumps(today, allow_nan=False)


def test_audit_preferences_exposes_desktop_file_write(workspace):
    settings, db = workspace
    import_legacy_data(db, settings)
    _write(settings.data_dir / "pet_ui.json", {"size": 136, "dnd": True, "sound": False, "reduced_motion": False})
    prefs = get_preferences(settings, db)
    assert prefs["dnd"] is True
    assert prefs["sound"] is False


def test_audit_failed_videos_source_is_not_marked_imported(tmp_path: Path, monkeypatch):
    import classmate.legacy_import as li

    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    run = settings.data_dir / "videos" / "runFlaky"
    _write(run / "timeline.json", {"title": "偶发读失败", "bvid": "BVFLAKY", "duration": 10, "sections": []})
    _write(run / "run.json", {"status": "completed"})
    _write(run / "note.md", "# 笔记\n")
    db = Database(settings.data_dir / "classmate.db")
    original = li._safe_json
    state = {"fail": True}

    def flaky(path, warnings, label, failures=None):
        if state["fail"] and str(path).endswith("timeline.json"):
            warnings.append("simulated read failure")
            if failures is not None:
                failures.append("simulated read failure")
            return None
        return original(path, warnings, label, failures)

    monkeypatch.setattr(li, "_safe_json", flaky)
    first = import_legacy_data(db, settings)
    assert first.get("degraded") is True
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM legacy_imports WHERE source_name='videos'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM legacy_imports WHERE source_name='bundle'").fetchone()[0] == 0

    state["fail"] = False
    second = import_legacy_data(db, settings)
    assert not second.get("degraded")
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM legacy_imports WHERE source_name='videos'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM legacy_imports WHERE source_name='bundle'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1


def test_audit_concept_and_pitfall_ownership_uses_source_ref(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, source_ref) "
            "VALUES ('B', 'learned', 0.7, 1, 'other-first', 'other-last', 'other-source')"
        )
    _write(
        tmp_path / "learner.json",
        {
            "name": "阿岚",
            "learned_concepts": ["A", "B"],
            "pitfalls_hit": [{"error": "e1", "cause": "c", "date": "2026-12-17"}],
        },
    )
    assert not import_legacy_data(db, settings).get("degraded")
    with db.read() as conn:
        rows = {r["name"]: dict(r) for r in conn.execute("SELECT name, last_at, source_ref FROM concepts")}
        assert rows["A"]["source_ref"] == "learner.json"
        assert rows["B"]["source_ref"] == "other-source" and rows["B"]["last_at"] == "other-last"
        assert conn.execute("SELECT source_ref FROM pitfalls WHERE error='e1'").fetchone()[0] == "learner.json"
    # Simulate another source taking ownership; legacy removal must not delete it.
    with db.transaction() as conn:
        conn.execute("UPDATE concepts SET source_ref='other-source' WHERE name='A'")
        conn.execute("UPDATE pitfalls SET source_ref='other-source' WHERE error='e1'")

    _write(tmp_path / "learner.json", {"name": "阿岚", "learned_concepts": [], "pitfalls_hit": []})
    assert not import_legacy_data(db, settings).get("degraded")
    with db.read() as conn:
        assert conn.execute("SELECT source_ref FROM concepts WHERE name='A'").fetchone()[0] == "other-source"
        assert conn.execute("SELECT source_ref FROM pitfalls WHERE error='e1'").fetchone()[0] == "other-source"
