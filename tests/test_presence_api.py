"""Contract tests for the browser-extension presence beacon route."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.desktop_runs import read_ui_t, read_watching, write_watching

TOKEN = "presence-token-456"
BVID = "BV14Cetz4E43"
SOURCE_URL = f"https://www.bilibili.com/video/{BVID}?p=17"


def _make_run(settings: Settings, run_id: str, *, source_url: str = "", bvid: str = "") -> None:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps(
            {"title": "跟播测试课", "source_url": source_url, "bvid": bvid, "duration": 100.0, "sections": []}
        ),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n", encoding="utf-8")


@pytest.fixture()
def app_ctx(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False)
    _make_run(settings, "run_presence", source_url=SOURCE_URL, bvid=BVID)
    return app, settings


def _auth():
    return {"X-ClassMate-Token": TOKEN}


def test_presence_rejects_missing_or_bad_token_and_non_loopback_origin(app_ctx):
    app, _ = app_ctx
    with TestClient(app) as client:
        missing = client.post("/api/v1/presence", json={"url": SOURCE_URL, "current_time": 1.0})
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "unauthorized"

        bad = client.post("/api/v1/presence", headers={"X-ClassMate-Token": "wrong"}, json={"url": SOURCE_URL})
        assert bad.status_code == 401

        forbidden = client.post(
            "/api/v1/presence",
            headers={"Origin": "https://evil.example", **_auth()},
            json={"url": SOURCE_URL, "current_time": 1.0},
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == "forbidden_origin"


def test_presence_matches_url_and_writes_player_state(app_ctx):
    app, settings = app_ctx
    watched_url = f"https://www.bilibili.com/video/{BVID}?p=17&t=92&vd_source=abc"
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": watched_url, "current_time": 72.5, "playing": True, "source": "player"},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["run_id"] == "run_presence"
    assert body["t"] == pytest.approx(72.5)
    assert body["playing"] is True
    assert body["source"] == "player"
    assert body["fresh"] is True

    state_path = settings.data_dir / "videos" / "run_presence" / "ui_state.json"
    stored = json.loads(state_path.read_text(encoding="utf-8"))
    assert stored["t"] == pytest.approx(72.5)
    assert stored["source"] == "player"
    assert stored["playing"] is True
    ui = read_ui_t(settings, "run_presence")
    assert ui["source"] == "player" and ui["fresh"] is True


def test_presence_accepts_legacy_time_field(app_ctx):
    app, settings = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": SOURCE_URL, "time": 12.0, "playing": False},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["t"] == pytest.approx(12.0)
    ui = read_ui_t(settings, "run_presence")
    assert ui["t"] == pytest.approx(12.0)


def test_presence_playing_false_still_reports_position(app_ctx):
    app, settings = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": SOURCE_URL, "current_time": 40.0, "playing": False},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["t"] == pytest.approx(40.0)
    assert body["playing"] is False
    # 位置仍被写入；是否“跟播中”由控制器按 fresh/source 判断，不在此上报。
    ui = read_ui_t(settings, "run_presence")
    assert ui["t"] == pytest.approx(40.0)
    assert ui["playing"] is False


def test_presence_no_match_writes_watching_not_ui_state(app_ctx):
    """Unknown URL: 200 watching JSON, no run created, no ui_state written."""
    app, settings = app_ctx
    unknown = "https://www.youtube.com/watch?v=AAAAAAAAAAA"
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": unknown, "current_time": 5.0, "title": "陌生视频", "playing": True},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["matched"] is False
    assert body["reason"] == "watching"
    assert body["t"] == pytest.approx(5.0)
    assert body["playing"] is True
    assert body["has_video"] is True
    assert body["title"] == "陌生视频"
    assert body["fresh"] is True

    watching = read_watching(settings)
    assert watching["url"] == unknown
    assert watching["title"] == "陌生视频"
    assert watching["current_time"] == pytest.approx(5.0)
    assert watching["playing"] is True
    assert watching["has_video"] is True
    assert watching["received_at"]
    # 未匹配：绝不写任何 run 的 ui_state，也不建课。
    assert not (settings.data_dir / "videos" / "run_presence" / "ui_state.json").exists()


def test_presence_has_video_false_never_writes_ui_state(app_ctx):
    """Text-note/home/search page: negative frame, no ui_state even if URL matches."""
    app, settings = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": SOURCE_URL, "current_time": 3.0, "title": "图文笔记", "has_video": False},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["matched"] is False
    assert body["reason"] == "watching"
    assert body["has_video"] is False
    assert body["playing"] is False
    assert body["t"] == pytest.approx(3.0)

    watching = read_watching(settings)
    assert watching["has_video"] is False
    assert watching["playing"] is False
    assert watching["title"] == "图文笔记"
    # 即使 URL 匹配已有 run，也绝不回写该 run 的播放头。
    assert not (settings.data_dir / "videos" / "run_presence" / "ui_state.json").exists()


def test_presence_watching_ttl_expires_after_window(app_ctx):
    app, settings = app_ctx
    write_watching(
        settings,
        url="https://www.youtube.com/watch?v=AAAAAAAAAAA",
        title="过期视频",
        current_time=12.0,
        playing=True,
        has_video=True,
    )
    fresh = read_watching(settings)
    assert fresh["fresh"] is True

    stale = datetime.now() - timedelta(seconds=30)
    write_watching(
        settings,
        url="https://www.youtube.com/watch?v=AAAAAAAAAAA",
        title="过期视频",
        current_time=12.0,
        playing=True,
        has_video=True,
        received_at=stale.isoformat(timespec="seconds"),
    )
    expired = read_watching(settings)
    assert expired["fresh"] is False
    assert expired["current_time"] == pytest.approx(12.0)


def test_presence_matched_run_state_wins_and_writes_ui_state(app_ctx):
    app, settings = app_ctx
    watched_url = f"https://www.bilibili.com/video/{BVID}?p=17&t=92"
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": watched_url, "current_time": 21.5, "playing": True, "has_video": True},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["matched"] is True
    assert body["run_id"] == "run_presence"
    assert body["has_video"] is True
    ui = read_ui_t(settings, "run_presence")
    assert ui["source"] == "player"
    assert ui["t"] == pytest.approx(21.5)
    assert ui["playing"] is True
    # 匹配 run 分支不写 watching 快照；watching 不得覆盖 run 状态。
    watching = read_watching(settings)
    assert watching["url"] == ""
    assert watching["has_video"] is False


def test_presence_missing_has_video_defaults_to_legacy_true(app_ctx):
    app, settings = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": SOURCE_URL, "current_time": 7.0, "playing": False},
        )
    assert res.status_code == 200
    assert res.json()["has_video"] is True
    ui = read_ui_t(settings, "run_presence")
    assert ui["t"] == pytest.approx(7.0)


def test_presence_rejects_unknown_run_id(app_ctx):
    app, _ = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": SOURCE_URL, "current_time": 1.0, "run_id": "does_not_exist"},
        )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "validation_error"


def test_presence_rejects_bad_urls_and_negative_time(app_ctx):
    app, _ = app_ctx
    with TestClient(app) as client:
        for bad_url in ("", "ftp://example.com/video/1", "javascript:alert(1)"):
            res = client.post("/api/v1/presence", headers=_auth(), json={"url": bad_url, "current_time": 1.0})
            assert res.status_code == 422, bad_url

        too_long = "https://example.com/" + "a" * 2048
        res = client.post("/api/v1/presence", headers=_auth(), json={"url": too_long, "current_time": 1.0})
        assert res.status_code == 422

        res = client.post(
            "/api/v1/presence", headers=_auth(), json={"url": SOURCE_URL, "current_time": -1.0}
        )
        assert res.status_code == 422


def test_presence_explicit_run_id_writes_to_that_run(app_ctx):
    app, settings = app_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": "https://www.youtube.com/watch?v=AAAAAAAAAAA", "current_time": 33.0, "run_id": "run_presence"},
        )
    assert res.status_code == 200
    assert res.json()["run_id"] == "run_presence"
    ui = read_ui_t(settings, "run_presence")
    assert ui["t"] == pytest.approx(33.0)
    assert ui["source"] == "player"


def test_presence_fresh_expires_after_ttl_window(app_ctx):
    app, settings = app_ctx
    with TestClient(app) as client:
        fresh = client.post(
            "/api/v1/presence",
            headers=_auth(),
            json={"url": SOURCE_URL, "current_time": 8.0, "playing": True},
        )
    assert fresh.status_code == 200
    assert fresh.json()["fresh"] is True

    state_path = settings.data_dir / "videos" / "run_presence" / "ui_state.json"
    stored = json.loads(state_path.read_text(encoding="utf-8"))
    stored["updated_at"] = (datetime.now() - timedelta(seconds=30)).isoformat(timespec="seconds")
    state_path.write_text(json.dumps(stored), encoding="utf-8")

    ui = read_ui_t(settings, "run_presence")
    assert ui["fresh"] is False
    assert ui["source"] == "player"
    assert ui["t"] == pytest.approx(8.0)


def test_presence_accepts_chrome_extension_origin_with_valid_token(app_ctx):
    """MV3 background fetch sends Origin: chrome-extension://<id>; token still required."""
    app, settings = app_ctx
    ext = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/presence",
            headers={"Origin": ext, **_auth()},
            json={"url": SOURCE_URL, "current_time": 15.0, "playing": True},
        )
        assert res.status_code == 200
        assert res.headers.get("access-control-allow-origin") == ext
        no_token = client.post(
            "/api/v1/presence",
            headers={"Origin": ext},
            json={"url": SOURCE_URL, "current_time": 15.0, "playing": True},
        )
        assert no_token.status_code == 401
    ui = read_ui_t(settings, "run_presence")
    assert ui["t"] == pytest.approx(15.0)
    assert ui["source"] == "player" and ui["playing"] is True
