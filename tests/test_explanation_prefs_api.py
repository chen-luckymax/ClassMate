"""API tests: explanation-prefs read/write API and explanation focus-field passthrough."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database, ValidationError
from classmate.learner import LearnerRepository
from classmate.tutor.focus_flow import normalize_explanation_prefs
from classmate.tutor.prompting import build_prompt

TOKEN = "test-token-prefs"


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def app_ctx(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    _write(tmp_path / "learner.json", {"name": "小测", "learned_concepts": [], "pitfalls_hit": []})
    run = data / "videos" / "run_api"
    _write(run / "subtitle.json", {"cues": [{"start": 0, "end": 9, "text": "切片是 Go 的动态数组，底层是数组加长度和容量"}]})
    _write(run / "timeline.json", {"title": "接口测试课", "duration": 100.0, "sections": []})
    _write(run / "run.json", {"status": "completed"})
    db = Database(data / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False, sse_poll=0.02, sse_heartbeat=0.05)
    return app, db, settings


def _auth():
    return {"X-ClassMate-Token": TOKEN}


def test_explanation_prefs_defaults(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        assert client.get("/api/v1/learner/explanation-preferences").status_code == 401
        res = client.get("/api/v1/learner/explanation-preferences", headers=_auth())
    assert res.status_code == 200
    body = res.json()
    assert body["preferences"] == {}
    assert body["effective"] == {"style": "conclusion_first", "analogy": False, "length": "brief"}


def test_explanation_prefs_patch_writes_and_persists(app_ctx):
    app, db, _ = app_ctx
    with TestClient(app) as client:
        res = client.patch(
            "/api/v1/learner/explanation-preferences",
            headers=_auth(),
            json={"style": "derivation_first", "analogy": True, "length": "detailed"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["effective"] == {"style": "derivation_first", "analogy": True, "length": "detailed"}

        raw = LearnerRepository(db).list_preferences()
        assert raw == {
            "explanation.style": "derivation_first",
            "explanation.analogy": True,
            "explanation.length": "detailed",
        }

        again = client.get("/api/v1/learner/explanation-preferences", headers=_auth())
        assert again.status_code == 200
        assert again.json()["effective"] == body["effective"]


def test_explanation_prefs_rejects_invalid_and_empty(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        no_token = client.patch("/api/v1/learner/explanation-preferences", json={"style": "brief"})
        assert no_token.status_code == 401

        bad_style = client.patch(
            "/api/v1/learner/explanation-preferences", headers=_auth(), json={"style": "bullets"}
        )
        assert bad_style.status_code == 422

        bad_length = client.patch(
            "/api/v1/learner/explanation-preferences", headers=_auth(), json={"length": "long"}
        )
        assert bad_length.status_code == 422

        for bad_analogy_value in ("yes", "no", "on", "off", "1", "0", {"x": 1}):
            bad_analogy = client.patch(
                "/api/v1/learner/explanation-preferences", headers=_auth(), json={"analogy": bad_analogy_value}
            )
            assert bad_analogy.status_code == 422, bad_analogy_value

        unknown = client.patch(
            "/api/v1/learner/explanation-preferences", headers=_auth(), json={"mystery": 1}
        )
        assert unknown.status_code == 422

        empty = client.patch("/api/v1/learner/explanation-preferences", headers=_auth(), json={})
        assert empty.status_code == 422


def test_prefs_feed_tutor_prompt(app_ctx):
    app, db, _ = app_ctx
    with TestClient(app) as client:
        res = client.patch(
            "/api/v1/learner/explanation-preferences",
            headers=_auth(),
            json={"style": "derivation_first", "analogy": True, "length": "detailed"},
        )
        assert res.status_code == 200
    raw = LearnerRepository(db).list_preferences()
    assert normalize_explanation_prefs(raw) == {
        "style": "derivation_first",
        "analogy": True,
        "length": "detailed",
    }
    prompt = build_prompt("什么是切片？", [], {"preferences": raw})
    assert "先推导再给结论" in prompt
    assert "可以用生活化比喻" in prompt
    assert "回答可以展开讲透" in prompt


def test_repository_set_preferences_batch_atomic(app_ctx):
    _, db, _ = app_ctx
    assert db.initialize() == Database.supported_version()
    repo = LearnerRepository(db)

    assert repo.set_preferences({}) == {}

    written = repo.set_preferences(
        {
            "explanation.style": "derivation_first",
            "explanation.analogy": True,
            "explanation.length": "normal",
        }
    )
    assert written == {
        "explanation.style": "derivation_first",
        "explanation.analogy": True,
        "explanation.length": "normal",
    }
    assert repo.list_preferences() == written

    with pytest.raises(ValidationError):
        repo.set_preferences({"explanation.style": "brief", "bad key!": 1})
    # 失败批次整体回滚，已写入的三条保持不变
    assert repo.list_preferences() == written


def test_explanation_post_passes_focus_fields(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/explanations",
            headers=_auth(),
            json={
                "question": "切片怎么扩容？",
                "media_id": "run_api",
                "playhead": 1.0,
                "concept": "切片",
                "focus_text": "切片是 Go 的动态数组",
                "focus_context": {"kind": "video", "content": "切片是 Go 的动态数组", "timecode": "00:00"},
                "level": "L2",
                "strategy": "what",
                "source_kind": "video",
            },
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["level"] == "L2"
    assert body["strategy"] == "what"
    assert body["source_kind"] == "video"
    assert body["focus_text"] == "切片是 Go 的动态数组"
    assert body["verdict"] == ""

    with TestClient(app) as client:
        legacy = client.post("/api/v1/explanations", headers=_auth(), json={"question": "切片是什么？"})
    assert legacy.status_code == 200
    legacy_body = legacy.json()
    assert legacy_body["level"] == ""
    assert legacy_body["strategy"] == ""
    assert legacy_body["source_kind"] == ""
    assert legacy_body["verdict"] == ""
    assert legacy_body["focus_text"] == ""

    with TestClient(app) as client:
        bad_level = client.post(
            "/api/v1/explanations", headers=_auth(), json={"question": "切片是什么？", "level": "L9"}
        )
    assert bad_level.status_code == 422

    with TestClient(app) as client:
        unknown_field = client.post(
            "/api/v1/explanations", headers=_auth(), json={"question": "切片是什么？", "mystery": 1}
        )
    assert unknown_field.status_code == 422


def test_explanation_openapi_schema(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        spec = client.get("/api/v1/openapi.json", headers=_auth()).json()
    assert "/api/v1/learner/explanation-preferences" in spec["paths"]
    out = spec["components"]["schemas"]["ExplanationOut"]["properties"]
    for field in ("level", "strategy", "source_kind", "verdict", "focus_text"):
        assert field in out
    assert "ExplanationPreferencesOut" in spec["components"]["schemas"]
    assert "ExplanationPreferencesPatch" in spec["components"]["schemas"]


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in text.strip().split("\n\n"):
        event_name = ""
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if event_name and data is not None:
            events.append((event_name, data))
    return events


def test_stream_start_event_carries_level_and_source_kind(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/explanations/stream",
            headers=_auth(),
            json={
                "question": "切片怎么扩容？",
                "media_id": "run_api",
                "playhead": 1.0,
                "concept": "切片",
                "focus_text": "切片底层是数组加长度和容量",
                "level": "L3",
                "strategy": "example",
                "source_kind": "code",
            },
        )
    assert res.status_code == 200
    events = _parse_sse(res.text)
    names = [name for name, _ in events]
    assert names[0] == "status" and names[-1] == "done"
    start = events[names.index("start")][1]
    done = events[-1][1]
    assert start["level"] == "L3"
    assert start["source_kind"] == "code"
    assert done["level"] == "L3"
    assert done["source_kind"] == "code"
    assert done["focus_text"] == "切片底层是数组加长度和容量"
    assert done["verdict"] == ""
