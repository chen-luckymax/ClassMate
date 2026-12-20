"""P2a note read link: transcript/subtitle cues exposed, empty when absent."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database

TOKEN = "note-cues-token"


def _seed_run(settings: Settings, run_id: str, with_subtitles: bool) -> None:
    folder = Path(settings.data_dir) / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "字幕联调课", "duration": 20.0, "sections": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n", encoding="utf-8")
    if with_subtitles:
        cues = [
            {"start": 0.0, "end": 4.0, "text": "结构体 tag 是什么"},
            {"start": 4.0, "end": 9.0, "text": "用 Marshal 把结构体转成 JSON"},
        ]
        (folder / "subtitle.json").write_text(
            json.dumps({"cues": cues}, ensure_ascii=False),
            encoding="utf-8",
        )


@pytest.fixture()
def app_ctx(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    app = create_app(settings, db, token=TOKEN, auto_import=False)
    return app, db, settings


def _auth():
    return {"X-ClassMate-Token": TOKEN}


def test_note_with_subtitle_file_returns_cues(app_ctx):
    app, _, settings = app_ctx
    _seed_run(settings, "run_subs", with_subtitles=True)
    with TestClient(app) as client:
        res = client.get("/api/v1/notes/run_subs", headers=_auth())
    assert res.status_code == 200
    body = res.json()
    assert body["has_subtitles"] is True
    assert len(body["cues"]) == 2
    first = body["cues"][0]
    assert first["start"] == 0.0
    assert first["end"] == 4.0
    assert first["text"] == "结构体 tag 是什么"
    assert "section_title" in first


def test_note_without_subtitles_returns_empty_cues(app_ctx):
    app, _, settings = app_ctx
    _seed_run(settings, "run_plain", with_subtitles=False)
    with TestClient(app) as client:
        res = client.get("/api/v1/notes/run_plain", headers=_auth())
    assert res.status_code == 200
    body = res.json()
    assert body["has_subtitles"] is False
    assert body["cues"] == []


def test_note_reads_db_transcript_cues_when_no_file(app_ctx):
    app, db, settings = app_ctx
    _seed_run(settings, "run_db", with_subtitles=False)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO transcript_cues (media_id, start, end, text, section_title, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("run_db", 1.5, 6.0, "DB 里的转写分段", "第一节", "2026-01-01T00:00:00"),
        )
    with TestClient(app) as client:
        res = client.get("/api/v1/notes/run_db", headers=_auth())
    assert res.status_code == 200
    body = res.json()
    assert body["has_subtitles"] is True
    assert body["cues"][0]["text"] == "DB 里的转写分段"
    assert body["cues"][0]["section_title"] == "第一节"
