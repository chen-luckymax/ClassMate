"""P9 Feynman retelling: one-question prompts, judge, persistence, API, evidence."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.retell import (
    STAGES,
    evaluate_answer,
    model_evaluate,
    single_question,
    stage_question,
)
from classmate.retell_store import RetellStore

TOKEN = "retell-token"
GOOD = {
    "explain": "通道就是用来在多个协程之间传递数据的，发送方把值放进去，接收方取出来，双方不用直接互相等待。",
    "example": "比如两个协程传结果时，因为通道自带等待，所以发送方没准备好时接收方就会先停住，这样就不用加锁。",
    "edge": "最容易错的地方是关闭通道后还继续发送，如果条件变了就会 panic，所以要注意由发送方来关闭。",
}


def _one_question(text: str) -> bool:
    return text.count("？") + text.count("?") == 1 and "？" in text


def test_stage_questions_are_normative_and_single():
    for stage in range(len(STAGES)):
        for retry in (False, True):
            question = stage_question(stage, "通道", retry=retry)
            assert question and _one_question(question)
    assert "一句话" in stage_question(0, "通道", retry=True)


def test_single_question_keeps_only_first_question():
    cleaned = single_question("先夸一句？再问第二个？", "默认问题？")
    assert cleaned == "先夸一句？"
    assert _one_question(single_question("没有问号但说了不少。", "那「通道」是干什么的？"))
    assert single_question("   ", "默认问题？") == "默认问题？"


def test_local_judge_three_stages_and_copy_guard():
    for stage in ("explain", "example", "edge"):
        result = evaluate_answer(stage, GOOD[stage], "通道")
        assert result.verdict == "pass", (stage, result)
        assert result.score >= 70 and result.feedback
    short = evaluate_answer("explain", "通道", "通道")
    assert short.verdict == "fail" and not short.feedback.startswith("好")
    source = "通道是协程之间通信用的管道，发送方把数据放进通道，接收方从通道里把数据取出来，双方通过通道同步，不必直接互相等待。"
    copied = evaluate_answer("explain", source, "通道", source)
    assert copied.score <= 45 and copied.verdict != "pass"
    assert "原讲解" in copied.feedback


def test_model_evaluate_parses_json_enforces_single_question_and_falls_back():
    def fake(prompt: str) -> str:
        assert "只输出一个 JSON 对象" in prompt
        return json.dumps(
            {
                "verdict": "pass",
                "score": 50,
                "feedback": "抓住了核心。",
                "next_question": "第一问？第二问？",
            },
            ensure_ascii=False,
        )

    judged = model_evaluate(
        fake, stage="explain", answer=GOOD["explain"], concept="通道",
        source_text="原讲解", history=[], fallback_question=stage_question(1, "通道"),
    )
    assert judged is not None
    assert judged.verdict == "pass" and judged.score == 70
    assert judged.next_question == "第一问？"

    assert model_evaluate(lambda _: "not json", stage="explain", answer="x", concept="通道",
                          source_text="", history=[], fallback_question="下一问？") is None

    def boom(_: str) -> str:
        raise RuntimeError("offline")

    assert model_evaluate(boom, stage="explain", answer="x", concept="通道",
                          source_text="", history=[], fallback_question="下一问？") is None


def _db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "data" / "classmate.db")
    db.initialize()
    return db


def test_store_three_stage_flow_records_mastery_evidence(tmp_path: Path):
    db = _db(tmp_path)
    store = RetellStore(db)
    first = store.start("run_retell", "通道", source_text="通道是协程通信的管道。")
    assert first["status"] == "active" and first["step"] == 1 and _one_question(first["question"])

    second = store.answer(first["id"], GOOD["explain"])
    assert second["status"] == "active" and second["stage"] == 1 and second["step"] == 2
    assert second["verdict"] == "pass" and second["feedback"]
    assert "例子" in second["question"]

    third = store.answer(first["id"], GOOD["example"])
    assert third["status"] == "active" and third["stage"] == 2 and third["step"] == 3
    assert "学错" in third["question"]

    done = store.answer(first["id"], GOOD["edge"])
    assert done["status"] == "completed" and not done["can_continue"] and done["question"] == ""
    assert "讲清楚了" in done["feedback"] and done["turn_count"] == 3

    with db.read() as conn:
        evidence = conn.execute(
            "SELECT concept, signal, score, source_ref FROM mastery_evidence WHERE source_ref LIKE 'retell:%'"
        ).fetchall()
        row = conn.execute("SELECT status, turns_json FROM retell_sessions WHERE id=?", (first["id"],)).fetchone()
    assert row["status"] == "completed" and len(json.loads(row["turns_json"])) == 3
    assert evidence and evidence[0]["signal"] == "self_check_pass"
    assert evidence[0]["concept"] == "通道" and 0 < evidence[0]["score"] <= 1


def test_store_retry_cap_and_six_turn_needs_review(tmp_path: Path):
    db = _db(tmp_path)
    store = RetellStore(db)
    started = store.start("run_retry", "通道")
    latest = started
    for _ in range(6):
        latest = store.answer(started["id"], "不知道")
    assert latest["status"] == "needs_review" and not latest["can_continue"]
    assert latest["turn_count"] == 6 and "建议回头" in latest["feedback"]
    with db.read() as conn:
        evidence = conn.execute(
            "SELECT signal, detail_json FROM mastery_evidence WHERE source_ref=?",
            (f"retell:{started['id']}",),
        ).fetchone()
    assert evidence is not None and evidence["signal"] == "self_check_fail"
    assert json.loads(evidence["detail_json"])["turns"] == 6


def test_one_active_session_per_run_and_end(tmp_path: Path):
    db = _db(tmp_path)
    store = RetellStore(db)
    first = store.start("run_two", "通道")
    second = store.start("run_two", "切片")
    assert store.get(first["id"])["status"] == "ended"
    assert store.active("run_two")["id"] == second["id"]
    ended = store.end(second["id"])
    assert ended["status"] == "ended" and not ended["can_continue"]
    assert store.active("run_two") is None


def _client(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data", profile_url="")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    app = create_app(settings, db, token=TOKEN, auto_import=False)
    return TestClient(app), db


def test_retell_api_flow_persists_chat_and_evidence(tmp_path: Path):
    client, db = _client(tmp_path)
    headers = {"X-ClassMate-Token": TOKEN}
    with client:
        started = client.post(
            "/api/v1/retell/start", headers=headers,
            json={"run_id": "run_api", "concept": "通道", "source_text": "通道是协程通信的管道。", "use_model": False},
        )
        assert started.status_code == 200, started.text
        first = started.json()
        assert first["step"] == 1 and _one_question(first["question"])
        session_id = first["id"]

        active = client.get("/api/v1/retell/active", headers=headers, params={"run_id": "run_api"})
        assert active.status_code == 200 and active.json()["id"] == session_id

        bad = client.post(f"/api/v1/retell/{session_id}/answer", headers=headers, json={"answer": "   "})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"

        replied = client.post(
            f"/api/v1/retell/{session_id}/answer", headers=headers,
            json={"answer": GOOD["explain"], "use_model": False},
        )
        assert replied.status_code == 200, replied.text
        assert replied.json()["stage"] == 1 and "例子" in replied.json()["question"]

        ended = client.post(f"/api/v1/retell/{session_id}/end", headers=headers)
        assert ended.status_code == 200 and ended.json()["status"] == "ended"

        conflict = client.post(
            f"/api/v1/retell/{session_id}/answer", headers=headers,
            json={"answer": GOOD["example"], "use_model": False},
        )
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "conflict"
        missing = client.get("/api/v1/retell/active", headers=headers, params={"run_id": "run_api"})
        assert missing.status_code == 200 and missing.json() is None

        history = client.get("/api/v1/chat", headers=headers, params={"run_id": "run_api"})
        assert history.status_code == 200, history.text
        messages = history.json()["messages"]
        sources = [row for row in messages if row.get("source") == "费曼复述"]
        assert len(sources) == 4
        assert [row["role"] for row in sources] == ["assistant", "user", "assistant", "assistant"]
        assert sources[0]["meta"]["retell_role"] == "question"
        assert sources[2]["meta"]["retell_role"] == "feedback"
        assert sources[3]["meta"]["retell_role"] == "end"

    with db.read() as conn:
        row = conn.execute(
            "SELECT json_extract(meta_json, '$.retell_role') AS role FROM chat_messages WHERE run_id='run_api'"
        ).fetchall()
    assert [r["role"] for r in row] == ["question", "answer", "feedback", "end"]