"""Local full-screen capture endpoint: JPEG data URL, downscaling and failures.

The real ``ImageGrab`` is patched in every case so the tests never depend on a
desktop session. Covered rules:

* successful grab returns a JPEG data URL; the longest side is capped and the
  aspect ratio is preserved, small images are not upscaled;
* a grab failure raises a readable ``ClassMateError`` (and the HTTP endpoint
  returns ``ok=False`` instead of pretending a screenshot exists);
* the endpoint still enforces the loopback token guard.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import ClassMateError, Database
from classmate.screen_shot import grab_screen_data_url

TOKEN = "screen-shot-test-token"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        llm_base_url="http://text.local/v1",
        llm_api_key="text-key",
        text_model="text-model",
        enable_vision=False,
    )


@pytest.fixture()
def app_ctx(tmp_path: Path):
    settings = _settings(tmp_path)
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False)
    return app, db, settings


def _auth() -> dict[str, str]:
    return {"X-ClassMate-Token": TOKEN}


def _fake_image(width: int, height: int) -> Image.Image:
    return Image.new("RGB", (width, height), color=(120, 160, 200))


def test_screenshot_downscales_large_screen_keeping_aspect(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("classmate.screen_shot._grab_image", lambda: _fake_image(2000, 1000))

    data_url = grab_screen_data_url(max_side=1600)

    assert data_url.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(data_url.split(",", 1)[1])
    image = Image.open(io.BytesIO(raw))
    image.load()
    assert max(image.size) == 1600
    # 2:1 aspect preserved -> 1600 x 800.
    assert image.size == (1600, 800)


def test_screenshot_small_image_is_not_upscaled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("classmate.screen_shot._grab_image", lambda: _fake_image(800, 600))

    data_url = grab_screen_data_url(max_side=1600)

    raw = base64.b64decode(data_url.split(",", 1)[1])
    image = Image.open(io.BytesIO(raw))
    image.load()
    assert image.size == (800, 600)


def test_screenshot_grab_failure_raises_readable_error(monkeypatch: pytest.MonkeyPatch):
    def _boom() -> Image.Image:
        raise RuntimeError("display unavailable")

    monkeypatch.setattr("classmate.screen_shot._grab_image", _boom)

    with pytest.raises(ClassMateError) as exc:
        grab_screen_data_url()
    assert exc.value.code == "screen_grab_failed"
    assert "display unavailable" in exc.value.message


def test_screenshot_endpoint_requires_token(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post("/api/v1/vision/screenshot")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "unauthorized"


def test_screenshot_endpoint_returns_data_url(app_ctx, monkeypatch: pytest.MonkeyPatch):
    app, _, _ = app_ctx
    monkeypatch.setattr("classmate.screen_shot._grab_image", lambda: _fake_image(1280, 720))

    with TestClient(app) as client:
        res = client.post("/api/v1/vision/screenshot", headers=_auth())

    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["error"] == ""
    assert body["image"].startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(body["image"].split(",", 1)[1])
    image = Image.open(io.BytesIO(raw))
    image.load()
    assert image.size == (1280, 720)


def test_screenshot_endpoint_failure_reports_reason_without_raising(app_ctx, monkeypatch: pytest.MonkeyPatch):
    app, _, _ = app_ctx

    def _boom() -> Image.Image:
        raise RuntimeError("no GDI access")

    monkeypatch.setattr("classmate.screen_shot._grab_image", _boom)

    with TestClient(app) as client:
        res = client.post("/api/v1/vision/screenshot", headers=_auth())

    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is False
    assert body["image"] == ""
    assert "no GDI access" in body["error"]
