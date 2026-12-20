"""API tests: explanation request history passthrough, bounds and legacy compat.

The tutor service owns ``clean_history`` (control-char stripping, injection
sanitization, per-turn / total length caps); these tests cover the API boundary:
history reaches ``explain`` intact, malformed turns are rejected, and old
clients that omit every optional field still work.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.tutor import TutorService

TOKEN = "test-token-history"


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


def _spy_explain(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Capture kwargs handed to ``TutorService.explain`` without touching the DB."""
    captured: dict[str, Any] = {}

    def fake_explain(self: TutorService, question: str, **kwargs: Any) -> dict[str, Any]:
        captured["question"] = question
        captured.update(kwargs)
        return {
            "id": "expl_spy",
            "answer": "支架回答",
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
    return captured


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


def test_explanation_post_passes_history_and_explain_fields(app_ctx, monkeypatch):
    captured = _spy_explain(monkeypatch)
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
                "focus_text": "切片是动态数组",
                "level": "L2",
                "strategy": "what",
                "source_kind": "video",
                "history": [
                    {"role": "user", "content": "上一问"},
                    {"role": "assistant", "content": "上一答"},
                ],
            },
        )
    assert res.status_code == 200, res.text
    assert captured["level"] == "L2"
    assert captured["strategy"] == "what"
    assert captured["source_kind"] == "video"
    assert captured["focus_text"] == "切片是动态数组"
    assert captured["history"] == [
        {"role": "user", "content": "上一问"},
        {"role": "assistant", "content": "上一答"},
    ]
    body = res.json()
    assert body["level"] == "L2"
    assert body["strategy"] == "what"
    assert body["source_kind"] == "video"
    assert body["focus_text"] == "切片是动态数组"


def test_explanation_stream_passes_history_and_fields(app_ctx, monkeypatch):
    captured = _spy_explain(monkeypatch)
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/explanations/stream",
            headers=_auth(),
            json={
                "question": "切片怎么扩容？",
                "media_id": "run_api",
                "focus_text": "底层是数组加长度和容量",
                "level": "L3",
                "strategy": "example",
                "source_kind": "code",
                "history": [{"role": "user", "content": "前一问"}],
            },
        )
    assert res.status_code == 200, res.text
    events = _parse_sse(res.text)
    names = [name for name, _ in events]
    assert names[0] == "status" and names[-1] == "done"
    start = events[names.index("start")][1]
    done = events[-1][1]
    assert start["level"] == "L3"
    assert start["source_kind"] == "code"
    assert done["level"] == "L3"
    assert done["source_kind"] == "code"
    assert done["focus_text"] == "底层是数组加长度和容量"
    assert captured["history"] == [{"role": "user", "content": "前一问"}]


def test_explanation_history_rejects_malformed_payloads(app_ctx):
    app, _, _ = app_ctx
    cases: list[dict[str, Any]] = [
        {"history": [{"role": "system", "content": "x"}]},
        {"history": [{"role": "user", "content": {"x": 1}}]},
        {"history": "not-a-list"},
        {"history": [{"role": "user", "content": "字" * 401}]},
        {"history": [{"role": "user", "content": "x"}] * 9},
        {"level": "L9"},
        {"strategy": "repeat"},
        {"source_kind": "audio"},
    ]
    with TestClient(app) as client:
        for index, extra in enumerate(cases):
            payload = {"question": "切片是什么？", **extra}
            res = client.post("/api/v1/explanations", headers=_auth(), json=payload)
            assert res.status_code == 422, (index, extra, res.text)


def test_explanation_legacy_request_without_optional_fields(app_ctx, monkeypatch):
    captured = _spy_explain(monkeypatch)
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post("/api/v1/explanations", headers=_auth(), json={"question": "切片是什么？"})
    assert res.status_code == 200, res.text
    assert captured["history"] is None
    assert captured["level"] == ""
    assert captured["strategy"] == ""
    assert captured["source_kind"] == ""
    assert captured["focus_text"] == ""
    body = res.json()
    assert body["level"] == ""
    assert body["strategy"] == ""
    assert body["source_kind"] == ""
    assert body["focus_text"] == ""


def test_explanation_stream_legacy_request_streams(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post("/api/v1/explanations/stream", headers=_auth(), json={"question": "切片是什么？"})
    assert res.status_code == 200, res.text
    events = _parse_sse(res.text)
    names = [name for name, _ in events]
    assert names[0] == "status" and names[-1] == "done"
    done = events[-1][1]
    assert done["level"] == ""
    assert done["strategy"] == ""
    assert done["source_kind"] == ""


def test_explanation_post_passes_text_source_kind(app_ctx, monkeypatch):
    """Subtitle/note selections both map to the ``text`` source kind on the wire."""
    captured = _spy_explain(monkeypatch)
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/explanations",
            headers=_auth(),
            json={
                "question": "这句在说什么？",
                "media_id": "run_api",
                "focus_text": "底层是数组加长度和容量",
                "level": "L1",
                "strategy": "plain",
                "source_kind": "text",
            },
        )
    assert res.status_code == 200, res.text
    assert captured["source_kind"] == "text"
    assert captured["focus_text"] == "底层是数组加长度和容量"
    assert captured["level"] == "L1"
    assert captured["strategy"] == "plain"
