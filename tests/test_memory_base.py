"""Unified SQLite memory base: learner profile, review state, and shared chat."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.chat_store import ChatStore
from classmate.config import Settings
from classmate.core import Database
from classmate.learner import LearnerRepository
from classmate.pet_controller import PetController
from classmate.pet_review import load_review_state, record_review_pass, save_review_state
from classmate.profile import ProfileStore
from classmate.tutor import TutorService

TOKEN = "memory-base-token"


def _settings(tmp_path: Path) -> Settings:
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    return Settings(root=tmp_path, data_dir=data, profile_url="")


# -- learner profile ---------------------------------------------------------


def test_profile_store_uses_sqlite_and_syncs_concepts(tmp_path: Path):
    settings = _settings(tmp_path)
    store = ProfileStore(settings)
    store.add_learned_concept("循环")
    store.add_pitfall("panic: nil pointer dereference", "忘记判空")

    assert not (tmp_path / "learner.json").exists(), "runtime must stop writing learner.json"
    assert (settings.data_dir / "classmate.db").is_file()

    # A fresh store (desktop restart) reads the same SQLite row.
    restarted = ProfileStore(settings)
    profile = restarted.get()
    assert profile["learned_concepts"] == ["循环"]
    assert profile["pitfalls_hit"][0]["error"] == "panic: nil pointer dereference"

    # The web API reads the same profile/concepts without a JSON import step.
    db = Database(settings.data_dir / "classmate.db")
    me = LearnerRepository(db).get_me()
    assert me["profile"]["learned_concepts"] == ["循环"]
    assert {row["name"] for row in me["concepts"]} == {"循环"}
    with db.read() as conn:
        pitfall = conn.execute("SELECT error, cause, source_ref FROM pitfalls").fetchone()
    assert pitfall["error"] == "panic: nil pointer dereference"
    assert pitfall["cause"] == "忘记判空"
    assert pitfall["source_ref"] == "profile"


def test_profile_store_imports_legacy_learner_json_once(tmp_path: Path):
    settings = _settings(tmp_path)
    legacy = {
        "name": "小林",
        "known_languages": ["python"],
        "learned_concepts": ["切片"],
        "pitfalls_hit": [{"error": "IndexError", "cause": "越界", "date": "2026-12-01"}],
    }
    (tmp_path / "learner.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

    store = ProfileStore(settings)
    profile = store.get()
    assert profile["name"] == "小林"
    assert profile["learned_concepts"] == ["切片"]
    assert profile["pitfalls_hit"][0]["error"] == "IndexError"

    db = Database(settings.data_dir / "classmate.db")
    me = LearnerRepository(db).get_me()
    assert me["profile"]["name"] == "小林"
    assert {row["name"] for row in me["concepts"]} == {"切片"}


def test_profile_store_explicit_path_remains_file_backed(tmp_path: Path):
    settings = _settings(tmp_path)
    target = tmp_path / "custom" / "learner.json"
    store = ProfileStore(settings, path=target)
    store.add_learned_concept("指针")
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["learned_concepts"] == ["指针"]
    assert not (settings.data_dir / "classmate.db").exists()


# -- review state ------------------------------------------------------------


def test_review_state_and_mastered_use_sqlite(tmp_path: Path):
    settings = _settings(tmp_path)
    assert record_review_pass(settings, "ex_1", "循环", today="2026-12-20") is True
    save_review_state(settings, {"last_ping": "2026-12-20", "reminded": {"2026-12-20": ["ex_1"]}})

    assert not (settings.data_dir / "pet_review.json").exists()
    state = load_review_state(settings)
    assert state["last_ping"] == "2026-12-20"
    assert state["reminded"] == {"2026-12-20": ["ex_1"]}
    assert state["mastered"] == {"ex_1": "2026-12-20"}

    db = Database(settings.data_dir / "classmate.db")
    with db.read() as conn:
        item = conn.execute("SELECT item_key, last_result, due_at FROM review_items WHERE item_key='ex_1'").fetchone()
        pref = conn.execute("SELECT value_json FROM learner_prefs WHERE key='pet_review_state'").fetchone()
        concept = conn.execute("SELECT name, source_ref FROM concepts WHERE name='循环'").fetchone()
    assert item["last_result"] == "mastered" and item["due_at"] is None
    assert json.loads(pref["value_json"]).get("mastered") is None
    assert concept is not None and concept["source_ref"] == "profile"


def test_review_state_imports_legacy_pet_review_json(tmp_path: Path):
    settings = _settings(tmp_path)
    legacy = {
        "version": 1,
        "last_ping": "2026-12-18",
        "reminded": {"2026-12-18": ["ex_old"]},
        "mastered": {"ex_old": "2026-12-17"},
    }
    (settings.data_dir / "pet_review.json").write_text(json.dumps(legacy), encoding="utf-8")

    state = load_review_state(settings)
    assert state["last_ping"] == "2026-12-18"
    assert state["reminded"] == {"2026-12-18": ["ex_old"]}
    assert state["mastered"] == {"ex_old": "2026-12-17"}

    db = Database(settings.data_dir / "classmate.db")
    with db.read() as conn:
        row = conn.execute("SELECT last_result FROM review_items WHERE item_key='ex_old'").fetchone()
        pref = conn.execute("SELECT value_json FROM learner_prefs WHERE key='pet_review_state'").fetchone()
    assert row["last_result"] == "mastered"
    assert json.loads(pref["value_json"]).get("mastered") is None
    assert not (tmp_path / "learner.json").exists()


def test_review_state_reconciles_legacy_pref_mastered_map(tmp_path: Path):
    settings = _settings(tmp_path)
    db = Database.from_settings(settings)
    db.initialize()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO learner_prefs (key, value_json, updated_at) VALUES (?,?,?)",
            (
                "pet_review_state",
                json.dumps({"last_ping": "2026-12-16", "reminded": {}, "mastered": {"ex_legacy": "2026-12-15"}}),
                "2026-12-16T08:00:00",
            ),
        )
    state = load_review_state(settings)
    assert state["mastered"] == {"ex_legacy": "2026-12-15"}
    with db.read() as conn:
        row = conn.execute("SELECT last_result FROM review_items WHERE item_key='ex_legacy'").fetchone()
        pref = conn.execute("SELECT value_json FROM learner_prefs WHERE key='pet_review_state'").fetchone()
    assert row["last_result"] == "mastered"
    assert json.loads(pref["value_json"]).get("mastered") is None


# -- shared chat -------------------------------------------------------------


def test_chat_store_roundtrip_and_sanitizes_data_url(tmp_path: Path):
    settings = _settings(tmp_path)
    store = ChatStore(settings)
    user_id = store.append(
        "run_1",
        "user",
        "这里没懂",
        meta={
            "focus_text": "切片扩容",
            "focus_context": {"section_id": "s1", "section_title": "切片"},
            "image": "data:image/png;base64," + "a" * 4000,
            "playhead": 12.5,
        },
    )
    pet_id = store.append(
        "run_1",
        "assistant",
        "先看长度和容量",
        source="依据课程",
        meta={"grounded": True, "mode": "scaffold", "anchors": [{"start": 10, "text": "切片"}]},
    )
    assert user_id > 0 and pet_id > user_id

    other = store.append("run_2", "user", "另一门课的问题")
    assert other > pet_id

    rows = store.messages("run_1")
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert rows[0]["content"] == "这里没懂"
    assert "image" not in rows[0]["meta"]  # base64 screenshot is never persisted
    assert rows[0]["meta"]["focus_context"]["section_id"] == "s1"
    assert rows[1]["source"] == "依据课程"
    assert rows[1]["meta"]["anchors"][0]["text"] == "切片"

    assert store.update(pet_id, content="更新后的回答", meta={"error": False})
    updated = store.messages("run_1")[1]
    assert updated["content"] == "更新后的回答"
    assert updated["meta"]["grounded"] is True
    assert store.messages("run_1", after_id=user_id)[0]["id"] == pet_id
    assert [row["content"] for row in store.messages("run_2")] == ["另一门课的问题"]


def _spy_explain(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_explain(self: TutorService, question: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "id": "expl_memory",
            "answer": "切片是动态数组",
            "anchors": [],
            "citations": [],
            "concept": kwargs.get("concept", ""),
            "grounded": True,
            "mode": "scaffold",
            "degraded": False,
            "level": kwargs.get("level", ""),
            "strategy": kwargs.get("strategy", ""),
            "source_kind": kwargs.get("source_kind", ""),
        }

    monkeypatch.setattr(TutorService, "explain", fake_explain)


def test_explanations_api_persists_history_for_both_ends(tmp_path: Path, monkeypatch):
    _spy_explain(monkeypatch)
    settings = _settings(tmp_path)
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False, sse_poll=0.02, sse_heartbeat=0.05)
    headers = {"X-ClassMate-Token": TOKEN}
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/explanations",
            headers=headers,
            json={
                "question": "切片怎么扩容？",
                "media_id": "run_shared",
                "playhead": 3.0,
                "concept": "切片",
                "focus_text": "切片是动态数组",
                "source_kind": "video",
            },
        )
        assert res.status_code == 200
        history = client.get("/api/v1/chat?run_id=run_shared", headers=headers)
        assert history.status_code == 200
        messages = history.json()["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert messages[0]["content"] == "切片怎么扩容？"
        assert messages[0]["meta"]["focus_text"] == "切片是动态数组"
        assert messages[1]["content"] == "切片是动态数组"
        assert messages[1]["source"] == "依据课程"
        assert messages[1]["meta"]["grounded"] is True

    # A separate desktop controller reading the same DB sees the web exchange.
    controller = PetController(settings, hotkey_spec="")
    controller.run = {"run_id": "run_shared"}
    chat = controller.current_chat()
    assert [m["role"] for m in chat] == ["user", "assistant"]
    assert chat[1]["content"] == "切片是动态数组"
    assert chat[1]["source"] == "依据课程"

    # Desktop writes are visible to the web endpoint (same SQLite transcript).
    controller._append_chat("run_shared", {"role": "user", "content": "桌面也问一句"})
    assert [m["role"] for m in ChatStore(db).messages("run_shared")][-1] == "user"
    assert ChatStore(db).messages("run_shared")[-1]["content"] == "桌面也问一句"

    # A fresh controller (restart) reloads the conversation from SQLite.
    restarted = PetController(settings, hotkey_spec="")
    restarted.run = {"run_id": "run_shared"}
    assert [m["content"] for m in restarted.current_chat()][-1] == "桌面也问一句"


def test_explanation_stream_persists_chat_history(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False, sse_poll=0.02, sse_heartbeat=0.05)
    headers = {"X-ClassMate-Token": TOKEN}

    from classmate.api_fast.routers import tutor as tutor_router

    def fake_chat(settings, question, **kwargs):
        from classmate.chat_reply import ChatReply

        kwargs["on_delta"]("第一段")
        return ChatReply("第一段，后面被中断", "通用", False)

    monkeypatch.setattr(tutor_router.chat_reply, "chat_reply", fake_chat)
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/explanations/stream",
            headers=headers,
            json={"question": "小页小页", "media_id": "run_chat", "use_model": True},
        )
        assert res.status_code == 200
        assert "第一段" in res.text
        messages = client.get("/api/v1/chat?run_id=run_chat", headers=headers).json()["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert messages[1]["content"] == "第一段，后面被中断"
        assert messages[1]["meta"]["mode"] == "chat"
        assert messages[1]["source"] == "通用"