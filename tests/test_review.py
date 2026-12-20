"""Review space contract tests: SRS rules, submission seeding, stats and quiz."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import ConflictError, Database, ValidationError
from classmate.review import ReviewService, classify_stage, focus_stats, grade_quiz, quiz_for, schedule_attempt

TOKEN = "review-token-123"


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _seed_submission(db: Database, *, key: str = "8eba5d443547", run_id: str = "run_review") -> None:
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO submissions (run_id, exercise_key, question, language, code, passed, verdict, feedback, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, key, "运行这段代码会输出什么？", "go", "fmt.Println(1)", 0, "incorrect", "输出不符合题目要求：应使用 omitempty。", "2026-12-16T11:39:36"),
        )


def _app_ctx(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    _write(tmp_path / "learner.json", {"name": "复盘同学", "learned_concepts": [], "pitfalls_hit": []})
    run = data / "videos" / "run_review"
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


def test_srs_rules_and_stage_classification():
    now = datetime(2026, 12, 17, 9, 0, 0)
    first = schedule_attempt(1.0, 2.5, "remembered", now=now)
    assert first["last_result"] == "correct" and first["interval_days"] == 3.0
    assert first["ease"] == 2.55 and first["due_at"] == "2026-12-20T09:00:00"
    later = schedule_attempt(first["interval_days"], first["ease"], "remembered", now=now)
    assert later["interval_days"] == 8.0 and later["ease"] == 2.6
    capped = schedule_attempt(60.0, 3.0, "remembered", now=now)
    assert capped["interval_days"] == 60.0 and capped["ease"] == 3.0
    forgot = schedule_attempt(30.0, 2.5, "forgot", now=now)
    assert forgot["interval_days"] == 1.0 and forgot["ease"] == 2.3 and forgot["last_result"] == "wrong"
    assert forgot["due_at"] == "2026-12-18T09:00:00"
    floored = schedule_attempt(5.0, 1.35, "forgot", now=now)
    assert floored["ease"] == 1.3
    with pytest.raises(ValueError):
        schedule_attempt(1.0, 2.5, "maybe", now=now)
    assert classify_stage("mastered", "2020-01-01T00:00:00", now=now) == "mastered"
    assert classify_stage("wrong", "2026-12-16T09:00:00", now=now) == "due"
    assert classify_stage("correct", "2026-12-20T09:00:00", now=now) == "scheduled"
    assert classify_stage("wrong", "", now=now) == "due"
    assert classify_stage("wrong", "not-a-date", now=now) == "due"


def test_overview_seeds_wrong_submissions_once_and_links_source(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    _seed_submission(db)
    service = ReviewService(db, settings)
    first = service.overview()
    assert [item["item_key"] for item in first["pending"]] == ["8eba5d443547"]
    item = first["pending"][0]
    assert item["question"].startswith("运行这段代码")
    assert "omitempty" in item["answer"]
    assert item["stage"] == "due" and item["source_run_id"] == "run_review"
    assert item["source_href"] == "/classroom?run=run_review"
    assert item["source_title"] == "复盘测试课"
    second = service.overview()
    assert [x["item_key"] for x in second["pending"]] == ["8eba5d443547"]
    assert second["stats"]["pending_count"] == 1 and second["stats"]["due_count"] == 1
    assert second["stats"]["mastered_count"] == 0
    assert second["focus"]["days"][-1]["date"] == datetime.now().date().isoformat()
    with db.read() as conn:
        rows = conn.execute("SELECT COUNT(*) FROM review_items WHERE item_key = '8eba5d443547'").fetchone()
    assert int(rows[0]) == 0
    remembered = service.attempt("8eba5d443547", "remembered", now=datetime.now())
    assert remembered["last_result"] == "correct"
    with db.read() as conn:
        rows = conn.execute("SELECT COUNT(*) FROM review_items WHERE item_key = '8eba5d443547'").fetchone()
    assert int(rows[0]) == 1


def test_attempt_mastered_reopen_and_focus_weak_stats(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    _seed_submission(db)
    now = datetime.now()
    today = now.date().isoformat()
    with db.transaction() as conn:
        for days_ago, minutes in ((0, 25.0), (1, 40.0), (3, 10.0)):
            day = (now.date() - timedelta(days=days_ago)).isoformat()
            conn.execute(
                "INSERT INTO focus_sessions (id, started_at, finished_at, minutes, label, source_ref) VALUES (?,?,?,?,?,?)",
                (f"focus_{days_ago}", f"{day}T09:00:00", f"{day}T09:25:00", minutes, "focus", "test"),
            )
        conn.execute("INSERT INTO focus_sessions (id, started_at, finished_at, minutes, label, source_ref) VALUES (?,?,?,?,?,?)",
                     ("focus_break", f"{today}T10:00:00", f"{today}T10:05:00", 5.0, "break", "test"))
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, mastery, confidence) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("指针", "confused", 0.2, 3, f"{today}T08:00:00", f"{today}T08:00:00", 0.25, 0.4),
        )
        conn.execute(
            "INSERT INTO misconceptions (id, concept, text, trigger_example, status, source_ref, media_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ("mis_1", "指针", "把值传递当成引用传递", "swap(a,b)", "open", "api", "run_review", f"{today}T08:00:00", f"{today}T08:00:00"),
        )
    service = ReviewService(db, settings)
    overview = service.overview(now=now)
    assert overview["focus"]["today_minutes"] == 25.0 and overview["focus"]["week_minutes"] == 75.0
    assert overview["focus"]["streak_days"] == 2
    assert len(overview["focus"]["days"]) == 7 and overview["focus"]["days"][-1]["minutes"] == 25.0
    assert overview["weak_concepts"][0]["name"] == "指针" and overview["weak_concepts"][0]["open_misconceptions"] == 1
    assert overview["weak_concepts"][0]["source_href"] == "/classroom?run=run_review"
    assert overview["misconceptions"][0]["id"] == "mis_1" and overview["misconceptions"][0]["source_href"] == "/classroom?run=run_review"

    remembered = service.attempt("8eba5d443547", "remembered", now=now)
    assert remembered["last_result"] == "correct" and remembered["interval_days"] == 3.0
    assert remembered["item"]["stage"] == "scheduled" and remembered["item"]["due_in_days"] == 3
    after = service.overview(now=now)
    assert after["stats"]["pending_count"] == 1 and after["stats"]["due_count"] == 0
    assert after["stats"]["scheduled_count"] == 1
    assert after["stats"]["answered_today"] == 1 and after["stats"]["correct_today"] == 1
    assert after["pending"][0]["stage"] == "scheduled"

    forgot = service.attempt("8eba5d443547", "forgot", now=now)
    assert forgot["last_result"] == "wrong" and forgot["interval_days"] == 1.0
    assert forgot["item"]["stage"] == "scheduled" and forgot["item"]["due_in_days"] == 1
    after_forgot = service.overview(now=now)
    assert after_forgot["stats"]["answered_today"] == 2 and after_forgot["stats"]["correct_today"] == 1
    assert after_forgot["stats"]["due_count"] == 0 and after_forgot["stats"]["scheduled_count"] == 1

    mastered = service.set_mastered("8eba5d443547", True, now=now)
    assert mastered["last_result"] == "mastered" and mastered["stage"] == "mastered" and mastered["due_at"] is None
    after_master = service.overview(now=now)
    assert after_master["stats"]["pending_count"] == 0 and after_master["stats"]["mastered_count"] == 1
    assert [x["item_key"] for x in after_master["mastered"]] == ["8eba5d443547"]
    with pytest.raises(ConflictError):
        service.attempt("8eba5d443547", "remembered", now=now)
    reopened = service.set_mastered("8eba5d443547", False, now=now)
    assert reopened["last_result"] == "wrong" and reopened["stage"] == "due"
    assert service.overview(now=now)["stats"]["pending_count"] == 1


def test_weak_concepts_only_include_evidence_backed(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    now = datetime.now().isoformat(timespec="seconds")
    with db.transaction() as conn:
        # 从未接触、没有任何作答 / 误解记录的概念，不应被列为薄弱点。
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, mastery, confidence) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("路人甲概念", "learning", 0.5, 0, now, now, 0.2, 0.2),
        )
        # 小测 / 练习作答过（mastery_evidence），即使 seen_count=0 也算有证据。
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, mastery, confidence) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("练习过概念", "confused", 0.3, 0, now, now, 0.3, 0.3),
        )
        conn.execute(
            "INSERT INTO mastery_evidence (concept, signal, score, weight, source_ref, media_id, detail_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("练习过概念", "wrong", 0.3, 1.0, "quiz:x", "", "{}", now),
        )
        # 有未解误解，即使 seen_count=0 也算有证据。
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, mastery, confidence) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("误解概念", "confused", 0.3, 0, now, now, 0.35, 0.3),
        )
        conn.execute(
            "INSERT INTO misconceptions (id, concept, text, trigger_example, status, source_ref, media_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ("mis_w", "误解概念", "还没搞懂这个", "", "open", "api", "", now, now),
        )
        # 已经练熟（掌握度 >= 0.7）且没有未解误解的概念，不应再出现在薄弱点里。
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, mastery, confidence) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("已掌握概念", "mastered", 0.9, 3, now, now, 1.0, 0.9),
        )
        conn.execute(
            "INSERT INTO mastery_evidence (concept, signal, score, weight, source_ref, media_id, detail_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("已掌握概念", "correct", 1.0, 1.0, "quiz:y", "", "{}", now),
        )
        # 仅复盘答错、没有 mastery_evidence 的概念：review 证据分支。
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, mastery, confidence) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("复盘概念", "learning", 0.4, 1, now, now, 0.4, 0.4),
        )
        conn.execute(
            "INSERT INTO review_items (id, item_key, question, answer, concept, due_at, interval_days, ease, "
            "last_result, source_ref, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("rv_w", "rv_w", "q", "a", "复盘概念", now, 1.0, 2.5, "wrong", "run", now, now),
        )

    service = ReviewService(db, settings)
    overview = service.overview()
    by_name = {item["name"]: item for item in overview["weak_concepts"]}
    assert "路人甲概念" not in by_name
    assert "已掌握概念" not in by_name
    assert "练习过概念" in by_name
    assert "误解概念" in by_name
    assert set(by_name["练习过概念"]["evidence"]) == {"quiz"}
    assert set(by_name["误解概念"]["evidence"]) == {"marked"}
    assert "review" in by_name["复盘概念"]["evidence"]


def test_focus_stats_empty_and_review_api_flow(tmp_path: Path):
    app, db, settings = _app_ctx(tmp_path)
    with TestClient(app) as client:
        db.initialize()
        _seed_submission(db, key="quiz_wrong_1")
        assert client.get("/api/v1/review").status_code == 401
        overview = client.get("/api/v1/review", headers=_auth())
        assert overview.status_code == 200
        body = overview.json()
        assert body["stats"]["pending_count"] == 1
        assert body["pending"][0]["item_key"] == "quiz_wrong_1"
        assert body["focus"]["today_minutes"] == 0.0 and len(body["focus"]["days"]) == 7

        bad = client.post("/api/v1/review/items/quiz_wrong_1/attempt", headers=_auth(), json={"result": "nope"})
        assert bad.status_code == 422
        missing = client.post("/api/v1/review/items/no_such/attempt", headers=_auth(), json={"result": "remembered"})
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
        remembered = client.post("/api/v1/review/items/quiz_wrong_1/attempt", headers=_auth(), json={"result": "remembered"})
        assert remembered.status_code == 200
        assert remembered.json()["item"]["stage"] == "scheduled"
        assert remembered.json()["interval_days"] == 3.0
        mastered = client.post("/api/v1/review/items/quiz_wrong_1/mastered", headers=_auth(), json={"mastered": True})
        assert mastered.status_code == 200 and mastered.json()["stage"] == "mastered"
        conflict = client.post("/api/v1/review/items/quiz_wrong_1/attempt", headers=_auth(), json={"result": "forgot"})
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "conflict"

        quiz_res = client.post("/api/v1/review/quiz", headers=_auth(), json={"run_id": "run_review"})
        assert quiz_res.status_code == 200
        quiz = quiz_res.json()
        assert quiz["run_id"] == "run_review" and quiz["title"] == "复盘测试课"
        assert quiz["source_href"] == "/classroom?run=run_review" and len(quiz["questions"]) == 1
        question = quiz["questions"][0]
        assert "answer_index" not in question and "omitempty" in question["options"]
        wrong_index = next(i for i, opt in enumerate(question["options"]) if opt != "omitempty")
        wrong = client.post(
            "/api/v1/review/quiz/grade",
            headers=_auth(),
            json={"run_id": "run_review", "question_key": question["key"], "selected_index": wrong_index},
        )
        assert wrong.status_code == 200 and wrong.json()["correct"] is False
        assert "omitempty" in wrong.json()["explanation"] and wrong.json()["source_href"] == "/classroom?run=run_review"
        right = client.post(
            "/api/v1/review/quiz/grade",
            headers=_auth(),
            json={"run_id": "run_review", "question_key": question["key"], "selected_index": wrong.json()["answer_index"]},
        )
        assert right.status_code == 200 and right.json()["correct"] is True
        bad_index = client.post(
            "/api/v1/review/quiz/grade",
            headers=_auth(),
            json={"run_id": "run_review", "question_key": question["key"], "selected_index": 99},
        )
        assert bad_index.status_code == 422
        stale = client.post(
            "/api/v1/review/quiz/grade",
            headers=_auth(),
            json={"run_id": "run_review", "question_key": "gone", "selected_index": 0},
        )
        assert stale.status_code == 404


def test_quiz_defaults_to_latest_note_and_reports_empty(tmp_path: Path):
    _, db, settings = _app_ctx(tmp_path)
    db.initialize()
    auto = quiz_for(settings, db, "")
    assert auto["run_id"] == "run_review" and len(auto["questions"]) == 1
    with db.read() as conn:
        stats = focus_stats(conn, datetime(2026, 12, 17, 12, 0, 0))
    assert stats["today_minutes"] == 0.0 and stats["streak_days"] == 0
    with pytest.raises(ValidationError):
        grade_quiz(settings, db, run_id="run_review", question_key="", selected_index=0)