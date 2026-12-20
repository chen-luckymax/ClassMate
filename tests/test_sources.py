"""B2 source adapter tests (offline fixtures, no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database, ValidationError
from classmate.legacy_import import import_legacy_data
from classmate.sources import (
    BilibiliAdapter,
    LocalFileAdapter,
    resolve_and_store_source,
    resolve_source,
    store_source_descriptor,
    YouTubeAdapter,
)


def _bilibili_info(**overrides):
    info = {
        "id": "BV14Cetz4E43",
        "title": "Go 入门 p17 结构体 tag",
        "uploader": "课程讲师",
        "duration": 600,
        "cid": 987654,
        "part": "结构体 tag",
        "subtitles": {
            "zh-Hans": [{"ext": "srt", "url": "https://example.invalid/zh.srt"}],
        },
        "automatic_captions": {
            "en": [{"ext": "vtt", "url": "https://example.invalid/en.vtt"}],
        },
    }
    info.update(overrides)
    return info


def test_bilibili_normalizes_page_and_subtitles():
    desc = resolve_source(
        "https://www.bilibili.com/video/BV14Cetz4E43/?p=17&spm_id_from=333.1007",
        metadata=_bilibili_info(),
    )
    assert desc.platform == "bilibili"
    assert desc.source_key == "bilibili:BV14Cetz4E43:p17"
    assert desc.course_key == "bilibili:BV14Cetz4E43"
    assert desc.url == "https://www.bilibili.com/video/BV14Cetz4E43?p=17"
    assert desc.title == "Go 入门 p17 结构体 tag"
    assert desc.duration == 600
    assert desc.video_id == "BV14Cetz4E43"
    assert desc.bvid == "BV14Cetz4E43" and desc.page == 17
    assert desc.capabilities["has_public_subtitles"] is True
    assert {(t.language, t.source, t.format) for t in desc.subtitle_tracks} == {
        ("zh-Hans", "manual", "srt"),
        ("en", "auto", "vtt"),
    }
    assert desc.warnings == []


def test_bilibili_variants_and_short_link():
    av = resolve_source("https://www.bilibili.com/video/av12345?p=2")
    assert av.source_key == "bilibili:av12345:p2"
    assert av.url == "https://www.bilibili.com/video/av12345?p=2"
    assert av.capabilities["has_public_subtitles"] is False
    assert av.warnings
    ep = resolve_source("https://www.bilibili.com/bangumi/play/ep9988")
    assert ep.source_key == "bilibili:ep9988"
    # bad page number falls back to 1
    assert resolve_source("https://www.bilibili.com/video/BV14Cetz4E43?p=oops").page == 1
    with pytest.raises(ValidationError):
        resolve_source("https://b23.tv/abcdef")
    expanded = resolve_source(
        "https://b23.tv/abcdef",
        metadata={"resolved_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=3"},
    )
    assert expanded.source_key == "bilibili:BV14Cetz4E43:p3"


def test_youtube_normalizes_all_url_forms():
    adapter = YouTubeAdapter()
    for url in (
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=30s",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://m.youtube.com/embed/dQw4w9WgXcQ",
    ):
        desc = adapter.resolve(url)
        assert desc.source_key == "youtube:dQw4w9WgXcQ"
        assert desc.url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        assert desc.title == "YouTube 视频 dQw4w9WgXcQ"
        assert desc.warnings
    with_captions = adapter.resolve(
        "https://youtu.be/dQw4w9WgXcQ",
        metadata={
            "title": "Demo",
            "duration": 42,
            "channel": "Channel",
            "subtitles": {"en": [{"ext": "vtt", "url": "https://example.invalid/en.vtt"}]},
        },
    )
    assert with_captions.capabilities["has_public_subtitles"] is True
    assert with_captions.uploader == "Channel"
    assert with_captions.subtitle_tracks[0].source == "manual"


def test_local_file_hash_dedupe_and_sibling_subtitles(tmp_path: Path):
    video = tmp_path / "lecture.mp4"
    video.write_bytes(b"fake-video-bytes")
    (tmp_path / "lecture.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    adapter = LocalFileAdapter()
    assert adapter.matches(str(video))
    desc = adapter.resolve(str(video))
    assert desc.platform == "local" and desc.kind == "file"
    assert desc.source_key.startswith("local:")
    assert desc.local_path == str(video.resolve())
    assert desc.capabilities["has_public_subtitles"] is True
    assert desc.subtitle_tracks[0].path.endswith("lecture.srt")
    assert desc.metadata["sha256"]

    renamed = tmp_path / "lecture-renamed.mp4"
    video.rename(renamed)
    desc2 = adapter.resolve(str(renamed))
    assert desc2.source_key == desc.source_key
    assert desc2.title == "lecture-renamed"

    with pytest.raises(ValidationError):
        adapter.resolve(str(tmp_path / "missing.mp4"))
    other = tmp_path / "note.txt"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(ValidationError):
        adapter.resolve(str(other))


def test_large_file_uses_sampled_fingerprint_without_full_read(tmp_path: Path):
    from classmate.sources.adapters import MAX_FULL_HASH_BYTES

    big = tmp_path / "huge.mp4"
    with big.open("wb") as fh:
        fh.truncate(MAX_FULL_HASH_BYTES + 4096)
        fh.seek(0)
        fh.write(b"head-bytes")
        fh.seek(MAX_FULL_HASH_BYTES)
        fh.write(b"tail-bytes")
    desc = LocalFileAdapter().resolve(str(big))
    assert desc.metadata["hash_mode"] == "sampled-sha256"
    assert desc.metadata["fingerprint"]
    assert "sha256" not in desc.metadata
    assert desc.metadata["size"] == MAX_FULL_HASH_BYTES + 4096


def test_local_allowed_roots_and_subtitle_path_constraints(tmp_path: Path):
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    video = allowed / "lesson.mp4"
    video.write_bytes(b"video")
    sub_ok = allowed / "lesson.srt"
    sub_ok.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    sub_out = outside / "secret.srt"
    sub_out.write_text("nope", encoding="utf-8")
    adapter = LocalFileAdapter(allowed_roots=[allowed])
    assert adapter.resolve(str(video)).source_key.startswith("local:")
    outside_video = outside / "other.mp4"
    outside_video.write_bytes(b"video")
    with pytest.raises(ValidationError):
        adapter.resolve(str(outside_video))
    with pytest.raises(ValidationError):
        adapter.resolve(str(video), metadata={"subtitle_paths": [str(sub_out)]})
    with pytest.raises(ValidationError):
        adapter.resolve(str(video), metadata={"subtitle_paths": [str(allowed / "missing.srt")]})
    desc = adapter.resolve(str(video), metadata={"subtitle_paths": [str(sub_ok)]})
    assert desc.subtitle_tracks[0].path == str(sub_ok.resolve())


def test_resolve_unknown_source_rejected(tmp_path: Path):
    with pytest.raises(ValidationError):
        resolve_source("not-a-url-or-existing-file")
    with pytest.raises(ValidationError):
        resolve_source("   ")


def test_store_descriptor_upserts_source_media_course_episode(tmp_path: Path):
    db = Database(tmp_path / "classmate.db")
    db.initialize()
    first = resolve_and_store_source(
        db,
        "https://www.bilibili.com/video/BV14Cetz4E43?p=1",
        metadata=_bilibili_info(title="第一页"),
    )
    second = resolve_and_store_source(
        db,
        "https://www.bilibili.com/video/BV14Cetz4E43?p=2",
        metadata=_bilibili_info(title="第二页"),
    )
    assert first["source_id"] != second["source_id"]
    assert first["media_id"] != second["media_id"]
    assert first["course_id"] == second["course_id"]
    assert first["episode_id"] != second["episode_id"]
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM course_episodes").fetchone()[0] == 2
        positions = [r[0] for r in conn.execute("SELECT position FROM course_episodes ORDER BY position")]
        assert positions == [1, 2]
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='source.resolved'").fetchone()[0] == 2

    # Re-resolving the identical payload is row- and event-idempotent.
    same = resolve_and_store_source(
        db,
        "https://www.bilibili.com/video/BV14Cetz4E43?p=1",
        metadata=_bilibili_info(title="第一页"),
    )
    assert same["source_id"] == first["source_id"]
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='source.resolved'").fetchone()[0] == 2

    # A real change updates in place and emits exactly one new event.
    again = resolve_and_store_source(
        db,
        "https://www.bilibili.com/video/BV14Cetz4E43?p=1",
        metadata=_bilibili_info(title="第一页改名"),
    )
    assert again["source_id"] == first["source_id"]
    assert again["media_id"] == first["media_id"]
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 2
        assert conn.execute("SELECT title FROM media WHERE media_key='bilibili:BV14Cetz4E43:p1'").fetchone()[0] == "第一页改名"
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='source.resolved'").fetchone()[0] == 3


def test_resolve_after_legacy_import_reuses_course_and_episode(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    run = settings.data_dir / "videos" / "run_demo"
    run.mkdir(parents=True)
    (run / "timeline.json").write_text(
        json.dumps({
            "title": "旧导入课 p17",
            "bvid": "BV14Cetz4E43",
            "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
            "duration": 600,
            "sections": [],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    (run / "run.json").write_text('{"status": "completed"}', encoding="utf-8")
    (run / "note.md").write_text("# 笔记\n", encoding="utf-8")
    db = Database(settings.data_dir / "classmate.db")
    assert not import_legacy_data(db, settings).get("degraded")
    with db.read() as conn:
        old = {
            "source": conn.execute("SELECT id FROM sources WHERE source_key='bilibili:BV14Cetz4E43:p17'").fetchone()[0],
            "media": conn.execute("SELECT id FROM media WHERE media_key='run_demo'").fetchone()[0],
            "course": conn.execute("SELECT id FROM courses").fetchone()[0],
            "episode": conn.execute("SELECT id FROM course_episodes").fetchone()[0],
        }
    result = resolve_and_store_source(
        db,
        "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
        metadata=_bilibili_info(),
    )
    assert result["source_id"] == old["source"]
    assert result["media_id"] == old["media"]
    assert result["course_id"] == old["course"]
    assert result["episode_id"] == old["episode"]
    with db.read() as conn:
        for table in ("sources", "media", "courses", "course_episodes"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1, table


def test_legacy_import_after_b2_resolve_reuses_rows(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    first = resolve_and_store_source(
        db,
        "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
        metadata=_bilibili_info(),
    )
    run = settings.data_dir / "videos" / "run_demo"
    run.mkdir(parents=True)
    (run / "timeline.json").write_text(
        json.dumps({
            "title": "旧导入课 p17",
            "bvid": "BV14Cetz4E43",
            "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
            "duration": 600,
            "sections": [],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    (run / "run.json").write_text('{"status": "completed"}', encoding="utf-8")
    (run / "note.md").write_text("# 笔记\n", encoding="utf-8")
    with db.read() as conn:
        before = {
            "course_title": conn.execute("SELECT title FROM courses").fetchone()[0],
            "episode_title": conn.execute("SELECT title FROM course_episodes").fetchone()[0],
            "media_status": conn.execute("SELECT status FROM media").fetchone()[0],
            "source_meta": json.loads(conn.execute("SELECT metadata_json FROM sources").fetchone()[0]),
        }
    assert not import_legacy_data(db, settings).get("degraded")
    with db.read() as conn:
        for table in ("sources", "media", "courses", "course_episodes"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1, table
        assert conn.execute("SELECT id FROM courses").fetchone()[0] == first["course_id"]
        assert conn.execute("SELECT id FROM course_episodes").fetchone()[0] == first["episode_id"]
        source_meta = json.loads(conn.execute("SELECT metadata_json FROM sources").fetchone()[0])
        media_row = conn.execute("SELECT media_key, metadata_json, status FROM media").fetchone()
        media_meta = json.loads(media_row[1])
        assert "capabilities" in source_meta and "subtitle_tracks" in source_meta
        assert media_row[0] == "bilibili:BV14Cetz4E43:p17"
        assert "source_key" in media_meta and media_meta.get("run_id") == "run_demo"
        assert conn.execute("SELECT title FROM courses").fetchone()[0] == before["course_title"]
        assert conn.execute("SELECT title FROM course_episodes").fetchone()[0] == before["episode_title"]
        assert media_row[2] == before["media_status"] == "ready"
        assert source_meta.get("video_id") == before["source_meta"].get("video_id") != ""
        assert source_meta.get("page") == before["source_meta"].get("page") == 17
    # Removing the legacy folder must not delete B2-owned rows (or leave an
    # orphan ingestion course); only the legacy note is pruned.
    import shutil
    shutil.rmtree(run)
    assert not import_legacy_data(db, settings).get("degraded")
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM course_episodes").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
        assert conn.execute("SELECT id FROM media").fetchone()[0] == first["media_id"]
        assert conn.execute("SELECT id FROM course_episodes").fetchone()[0] == first["episode_id"]


def test_b2_first_legacy_folder_rename_reuses_b2_rows(tmp_path: Path):
    import shutil

    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    first = resolve_and_store_source(
        db,
        "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
        metadata=_bilibili_info(),
    )
    run = settings.data_dir / "videos" / "run_a"
    run.mkdir(parents=True)
    (run / "timeline.json").write_text(
        json.dumps({
            "title": "旧导入课 p17",
            "bvid": "BV14Cetz4E43",
            "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
            "duration": 600,
            "sections": [],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    (run / "run.json").write_text('{"status": "completed"}', encoding="utf-8")
    (run / "note.md").write_text("# 笔记\n", encoding="utf-8")
    assert not import_legacy_data(db, settings).get("degraded")
    shutil.move(str(run), str(run.with_name("run_b")))
    assert not import_legacy_data(db, settings).get("degraded")
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM course_episodes").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
        media = conn.execute("SELECT id, status FROM media").fetchone()
        episode = conn.execute("SELECT id, title FROM course_episodes").fetchone()
        course = conn.execute("SELECT title FROM courses").fetchone()
        note_media = conn.execute("SELECT media_id FROM notes").fetchone()[0]
        assert media["id"] == first["media_id"] and media["status"] == "ready"
        assert episode["id"] == first["episode_id"] and episode["title"] == "Go 入门 p17 结构体 tag"
        assert course["title"] == "Go 入门 p17 结构体 tag"
        assert note_media == first["media_id"]


def test_schema_v4_migration_backfills_old_owned_rows(tmp_path: Path):
    import sqlite3
    from classmate.core.migrations import migration_3, migration_4

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE concepts (name TEXT PRIMARY KEY, status TEXT, strength REAL, seen_count INTEGER, first_at TEXT, last_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE pitfalls (id INTEGER PRIMARY KEY, error TEXT, cause TEXT, concept TEXT, hit_count INTEGER, first_at TEXT, last_at TEXT, UNIQUE(error, concept))"
    )
    conn.execute("CREATE TABLE legacy_imports (source_name TEXT PRIMARY KEY, source_hash TEXT, imported_at TEXT, summary_json TEXT)")
    conn.execute(
        "INSERT INTO concepts VALUES ('旧概念', 'learned', 0.95, 4, 'old', 'old')"
    )
    conn.execute("INSERT INTO concepts VALUES ('别人的概念', 'learned', 0.7, 1, 'old', 'old')")
    conn.execute("INSERT INTO pitfalls (error, cause, concept, hit_count, first_at, last_at) VALUES ('e1', 'c', '', 3, 'old', 'old')")
    conn.execute(
        "INSERT INTO legacy_imports VALUES ('learner.json', 'h', 'old', ?)",
        (json.dumps({"concepts": ["旧概念"], "pitfalls": [["e1", ""]]}),),
    )
    migration_3(conn)
    assert conn.execute("SELECT source_ref FROM concepts WHERE name='旧概念'").fetchone()[0] == ""
    migration_4(conn)
    assert conn.execute("SELECT source_ref FROM concepts WHERE name='旧概念'").fetchone()[0] == "learner.json"
    assert conn.execute("SELECT source_ref FROM concepts WHERE name='别人的概念'").fetchone()[0] == ""
    assert conn.execute("SELECT source_ref FROM pitfalls WHERE error='e1'").fetchone()[0] == "learner.json"
    conn.close()


def test_existing_v3_database_runs_v4_backfill():
    import sqlite3
    from classmate.core.migrations import apply_migrations

    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)")
    for version in (1, 2, 3):
        conn.execute("INSERT INTO schema_migrations VALUES (?,?,?)", (version, "old", "old"))
    conn.execute("CREATE TABLE concepts (name TEXT PRIMARY KEY, source_ref TEXT NOT NULL DEFAULT '')")
    conn.execute("CREATE TABLE pitfalls (id INTEGER PRIMARY KEY, error TEXT, concept TEXT, source_ref TEXT NOT NULL DEFAULT '')")
    conn.execute("CREATE TABLE legacy_imports (source_name TEXT PRIMARY KEY, summary_json TEXT)")
    conn.execute("INSERT INTO concepts (name) VALUES ('旧概念')")
    conn.execute("INSERT INTO pitfalls (error, concept) VALUES ('e1', '')")
    conn.execute(
        "INSERT INTO legacy_imports VALUES ('learner.json', ?)",
        (json.dumps({"concepts": ["旧概念"], "pitfalls": [["e1", ""]]}),),
    )
    conn.execute("PRAGMA user_version = 3")
    assert apply_migrations(conn) == Database.supported_version()
    assert conn.execute("SELECT source_ref FROM concepts WHERE name='旧概念'").fetchone()[0] == "learner.json"
    assert conn.execute("SELECT source_ref FROM pitfalls WHERE error='e1'").fetchone()[0] == "learner.json"
    conn.close()


def test_store_event_dedupes_reordered_metadata(tmp_path: Path):
    from dataclasses import replace

    db = Database(tmp_path / "classmate.db")
    db.initialize()
    desc = resolve_source("https://www.bilibili.com/video/BV14Cetz4E43?p=1", metadata=_bilibili_info())
    store_source_descriptor(db, replace(desc, metadata={"b": 2, "a": 1, "nested": {"y": 1, "x": 2}}))
    store_source_descriptor(db, replace(desc, metadata={"nested": {"x": 2, "y": 1}, "a": 1, "b": 2}))
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='source.resolved'").fetchone()[0] == 1


def test_local_symlinked_subtitle_outside_media_dir_is_skipped(tmp_path: Path):
    import os

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    video = allowed / "lesson.mp4"
    video.write_bytes(b"video")
    outside = tmp_path / "secret.srt"
    outside.write_text("secret", encoding="utf-8")
    link = allowed / "lesson.srt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("当前系统不允许创建符号链接")
    desc = LocalFileAdapter(allowed_roots=[allowed]).resolve(str(video))
    assert desc.subtitle_tracks == []
    assert any("跳过" in warning for warning in desc.warnings)


def test_service_requires_allowed_roots_for_local_files(tmp_path: Path):
    db = Database(tmp_path / "classmate.db")
    db.initialize()
    video = tmp_path / "lesson.mp4"
    video.write_bytes(b"video")
    with pytest.raises(ValidationError):
        resolve_and_store_source(db, str(video))
    ok = resolve_and_store_source(db, str(video), allowed_roots=[tmp_path])
    assert ok["descriptor"]["platform"] == "local"


def test_sources_resolve_api_and_contract(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token="test-token", auto_import=False)
    with TestClient(app) as client:
        assert client.post("/api/v1/sources/resolve", json={"source": "https://youtu.be/dQw4w9WgXcQ"}).status_code == 401
        ok = client.post(
            "/api/v1/sources/resolve",
            headers={"X-ClassMate-Token": "test-token"},
            json={
                "source": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
                "metadata": _bilibili_info(),
            },
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["descriptor"]["source_key"] == "bilibili:BV14Cetz4E43:p17"
        assert body["descriptor"]["subtitle_tracks"][0]["language"]
        assert body["media_id"] and body["course_id"] and body["episode_id"]
        bad = client.post(
            "/api/v1/sources/resolve",
            headers={"X-ClassMate-Token": "test-token"},
            json={"source": "not-a-real-source"},
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["code"]
        nan_body = (
            '{"source":"https://youtu.be/dQw4w9WgXcQ","metadata":{"duration":NaN,"x":Infinity}}'
        )
        bad_meta = client.post(
            "/api/v1/sources/resolve",
            headers={"X-ClassMate-Token": "test-token", "Content-Type": "application/json"},
            content=nan_body.encode("utf-8"),
        )
        assert bad_meta.status_code == 400
        assert bad_meta.json()["error"]["code"] == "validation_error"
    spec = app.openapi()
    assert "/api/v1/sources/resolve" in spec["paths"]
    assert "401" in spec["paths"]["/api/v1/sources/resolve"]["post"]["responses"]
    assert "401" not in spec["paths"]["/api/v1/health"]["get"]["responses"]