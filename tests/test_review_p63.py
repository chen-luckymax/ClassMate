"""P6.3 review bank: full inventory, attempt history, flags, mastered retention and quiz import."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.review import ReviewService, grade_quiz, quiz_for

TOKEN = "p63-token"


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _seed_submission(db: Database, *, key: str = "p63_wrong", run_id: str = "run_p63") -> None:
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO submissions (run_id, exercise_key, question, language, code, passed, verdict, feedback, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, key, "运行这段代码会输出什么？", "go", "fmt.Println(1)", 0, "incorrect", "应使用 omitempty。", "2026-12-16T11:39:36"),
        )


def _app_ctx(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    _write(tmp_path / "learner.json", {"name": "复盘同学", "learned_concepts": [], "pitfalls_hit": []})
    run = data / "videos" / "run_p63"
    _write(run / "timeline.json", {"title": "复盘测试课", "duration": 100.0, "sections": []})
    _write(run / "run.json", {"status": "completed"})
    note = (
        "# 复盘测试课\n\n"
        "## 结构体\n\n"
        "会踩的坑：`omitempty` 只能省略零值字段，记得写对标签。\n\n"
        "相关词：`json`、`int`、`string`。\n"
    )
    _write(run / "note.md", note)
    db = Database(data / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False)
    return app, db, settings


def _auth():
    return {"X-ClassMate-Token": TOKEN}


def test_overview_lists_bank_all_items_and_history_fields(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    _seed_submission(db)
    service = ReviewService(db, settings)
    overview = service.overview()

    assert len(overview["pending"]) == 1
    item = overview["pending"][0]
    assert overview["bank"] == overview["pending"]
    assert overview["all_items"] == overview["pending"] + overview["mastered"]
    assert item["times_reviewed"] == 0
    assert item["correct_count"] == 0
    assert item["last_reviewed_at"] is None
    assert item["starred"] is False
    assert item["needs_work"] is False
    assert item["recent_attempts"] == []
    assert item["next_due_at"] == item["due_at"]
    assert item["source_title"] == "复盘测试课"
    stats = overview["stats"]
    assert stats["pending_count"] == 1 and stats["due_count"] == 1
    assert stats["pending"] == 1 and stats["due"] == 1
    assert stats["starred"] == 0 and stats["needs_work"] == 0


def test_attempt_records_history_counters_and_forgot_marks_needs_work(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    _seed_submission(db)
    service = ReviewService(db, settings)
    now = datetime(2026, 12, 19, 10, 0, 0)

    remembered = service.attempt("p63_wrong", "remembered", now=now)
    assert remembered["last_result"] == "correct"
    item = remembered["item"]
    assert item["times_reviewed"] == 1
    assert item["correct_count"] == 1
    assert item["last_reviewed_at"] == now.isoformat(timespec="seconds")
    assert item["recent_attempts"] == [{"at": item["last_reviewed_at"], "result": "remembered"}]

    forgot = service.attempt("p63_wrong", "forgot", now=now)
    assert forgot["last_result"] == "wrong"
    item = forgot["item"]
    assert item["times_reviewed"] == 2
    assert item["correct_count"] == 1
    assert item["needs_work"] is True
    results = [attempt["result"] for attempt in item["recent_attempts"]]
    assert results == ["remembered", "forgot"]

    overview = service.overview(now=now)
    assert overview["stats"]["needs_work"] == 1
    # Both remembered and forgot keep the item inside the review bank.
    keys = [x["item_key"] for x in overview["bank"]]
    assert "p63_wrong" in keys


def test_flag_endpoint_updates_flags_and_404s_unknown(tmp_path: Path):
    app, db, settings = _app_ctx(tmp_path)
    db.initialize()
    _seed_submission(db)
    service = ReviewService(db, settings)

    flagged = service.flag("p63_wrong", starred=True, needs_work=False)
    assert flagged["starred"] is True
    overview = service.overview()
    assert overview["stats"]["starred"] == 1

    with pytest.raises(Exception) as exc:
        service.flag("no_such_key", starred=True)
    assert getattr(exc.value, "status_code", 404) == 404

    client = TestClient(app)
    res = client.post(
        "/api/v1/review/items/no_such/flag",
        headers=_auth(),
        json={"starred": True},
    )
    assert res.status_code == 404
    ok = client.post(
        "/api/v1/review/items/p63_wrong/flag",
        headers=_auth(),
        json={"needs_work": True},
    )
    assert ok.status_code == 200
    assert ok.json()["needs_work"] is True


def test_mastered_item_keeps_history_and_stays_in_all_items(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    _seed_submission(db)
    service = ReviewService(db, settings)
    now = datetime(2026, 12, 19, 10, 0, 0)

    service.attempt("p63_wrong", "remembered", now=now)
    mastered = service.set_mastered("p63_wrong", True, now=now)
    assert mastered["stage"] == "mastered"

    overview = service.overview(now=now)
    mastered_keys = [x["item_key"] for x in overview["mastered"]]
    all_keys = [x["item_key"] for x in overview["all_items"]]
    assert mastered_keys == ["p63_wrong"]
    assert "p63_wrong" in all_keys
    bank_keys = [x["item_key"] for x in overview["bank"]]
    assert "p63_wrong" not in bank_keys

    mastered_item = overview["mastered"][0]
    results = [a["result"] for a in mastered_item["recent_attempts"]]
    assert "remembered" in results and "mastered" in results


def test_quiz_wrong_answer_flows_into_review_bank(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    quiz = quiz_for(settings, db, "run_p63")
    question = quiz["questions"][0]
    wrong_index = next(i for i, opt in enumerate(question["options"]) if opt != "omitempty")

    graded = grade_quiz(
        settings,
        db,
        run_id="run_p63",
        question_key=question["key"],
        selected_index=wrong_index,
    )
    assert graded["correct"] is False

    service = ReviewService(db, settings)
    overview = service.overview()
    quiz_items = [x for x in overview["all_items"] if x["item_key"].startswith("quiz:")]
    assert len(quiz_items) == 1
    bank_item = quiz_items[0]
    assert bank_item["source_title"] == "复盘测试课"
    assert bank_item["concept"] == question["title"]
    assert bank_item["needs_work"] is True
    assert bank_item["recent_attempts"][0]["result"] == "forgot"


def test_study_heartbeat_api_is_idempotent_and_reports_stats(tmp_path: Path):
    app, db, _ = _app_ctx(tmp_path)
    db.initialize()
    client = TestClient(app)

    first = client.post(
        "/api/v1/study/heartbeat",
        headers=_auth(),
        json={"source": "classroom", "run_id": "run_p63", "seconds": 30, "client_id": "c1", "seq": 1},
    )
    assert first.status_code == 200
    body = first.json()
    assert body["ok"] is True
    assert body["accepted_seconds"] == 30.0
    assert body["today_minutes"] == pytest.approx(30.0 / 60.0)

    # Retry with the same client_id + seq must not accumulate twice.
    second = client.post(
        "/api/v1/study/heartbeat",
        headers=_auth(),
        json={"source": "classroom", "run_id": "run_p63", "seconds": 30, "client_id": "c1", "seq": 1},
    )
    assert second.status_code == 200
    assert second.json()["today_minutes"] == body["today_minutes"]

    bad = client.post(
        "/api/v1/study/heartbeat",
        headers=_auth(),
        json={"source": "bogus", "seconds": 30},
    )
    assert bad.status_code == 422

    stats = client.get("/api/v1/study/stats", headers=_auth())
    assert stats.status_code == 200
    payload = stats.json()
    assert payload["breakdown"]["by_source"]["classroom"] == pytest.approx(30.0 / 60.0)
    assert len(payload["days"]) == 7
