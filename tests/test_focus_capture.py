"""P2b focus-capture endpoint: OCR/VLM fallback, validation, auth and payload shape.

These tests do not load the real RapidOCR engine: the OCR runner factory is
patched with a fake so each case can assert the recognized text, the reported
source and the warnings deterministically. The VLM side goes through the real
request-building code against an httpx MockTransport, mirroring the vision wiring
tests.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.focus_capture import capture_focus
from classmate.llm import OpenAICompatibleClient

TOKEN = "focus-test-token"

# Minimal valid PNG bytes (1x1) so the magic-byte check passes; the fake OCR
# runner never decodes the image itself.
_PNG = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")

_GO_TEXT = 'func main() { fmt.Println("hello") }'


def _settings(tmp_path: Path, *, vision: bool) -> Settings:
    kwargs: dict[str, object] = {
        "root": tmp_path,
        "data_dir": tmp_path / "data",
        "llm_base_url": "http://text.local/v1",
        "llm_api_key": "text-key",
        "text_model": "text-model",
        "enable_vision": vision,
    }
    if vision:
        kwargs.update(
            vision_base_url="http://vision.local/v1",
            vision_api_key="vision-key",
            vision_model="doubao-seed-1-6-vision-250815",
        )
    return Settings(**kwargs)


class FakeOcr:
    """Stand-in for ``OCRRunner``; configurable recognized text / error."""

    def __init__(self, text: str = _GO_TEXT, error: str = ""):
        self._text = text
        self._error = error
        self.error = error

    @property
    def available(self) -> bool:
        return not self._error or "不可用" not in self._error

    def run(self, path: str):
        if self._error:
            return "", [], 0.0, self._error
        lines = [line for line in self._text.splitlines() if line.strip()]
        return self._text, lines, 0.95, ""


@pytest.fixture()
def app_ctx(tmp_path: Path):
    settings = _settings(tmp_path, vision=False)
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False)
    return app, db, settings


def _auth():
    return {"X-ClassMate-Token": TOKEN}


def _patch_ocr(monkeypatch: pytest.MonkeyPatch, text: str = _GO_TEXT, error: str = "") -> None:
    monkeypatch.setattr("classmate.focus_capture._ocr_runner", lambda: FakeOcr(text, error))


def test_capture_requires_token(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.post("/api/v1/vision/focus", json={"image": _PNG, "mode": "ocr"})
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "unauthorized"


def test_capture_rejects_bad_base64(app_ctx):
    app, _, settings = app_ctx
    with TestClient(app) as client:
        res = client.post("/api/v1/vision/focus", headers=_auth(), json={"image": "!!!not-base64!!!"})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "validation_error"


def test_capture_rejects_unsupported_format(app_ctx):
    app, _, _ = app_ctx
    raw = base64.b64encode(b"this is not an image").decode("ascii")
    with TestClient(app) as client:
        res = client.post("/api/v1/vision/focus", headers=_auth(), json={"image": raw})
    assert res.status_code == 422
    body = res.json()
    assert body["error"]["details"]["image"] == "bad_format"


def test_capture_rejects_oversized_image(app_ctx, monkeypatch: pytest.MonkeyPatch):
    app, _, settings = app_ctx
    big = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * (6 * 1024 * 1024)).decode("ascii")
    with TestClient(app) as client:
        res = client.post("/api/v1/vision/focus", headers=_auth(), json={"image": big})
    assert res.status_code == 422
    assert res.json()["error"]["details"]["image"] == "too_large"


def test_ocr_success_without_vision_reports_local_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(tmp_path, vision=False)
    _patch_ocr(monkeypatch)
    result = capture_focus(settings, _PNG, "auto", "")
    assert result["ok"] is True
    assert result["text"] == _GO_TEXT
    assert result["source"] == "ocr"
    assert result["fallback"] is False
    assert result["vision_configured"] is False
    assert any("未配置视觉模型" in warning for warning in result["warnings"])


def test_vlm_mode_rejected_when_vision_not_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from classmate.core import ClassMateError

    settings = _settings(tmp_path, vision=False)
    _patch_ocr(monkeypatch)
    with pytest.raises(ClassMateError) as exc:
        capture_focus(settings, _PNG, "vlm", "")
    assert exc.value.status_code == 422
    assert exc.value.code == "vision_not_configured"


def test_vlm_success_reports_vlm_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(tmp_path, vision=True)
    _patch_ocr(monkeypatch)
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": _GO_TEXT}}]})

    vision_client = OpenAICompatibleClient.for_vision(settings, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(OpenAICompatibleClient, "for_vision", lambda s, transport=None: vision_client)

    result = capture_focus(settings, _PNG, "auto", "重点看报错行")
    assert result["ok"] is True
    assert result["source"] == "vlm"
    assert result["fallback"] is False
    assert result["vision_configured"] is True
    payload = captured["payload"]
    assert payload["model"] == "doubao-seed-1-6-vision-250815"
    assert any(part.get("type") == "image_url" for part in payload["messages"][0]["content"])


def test_vlm_failure_falls_back_to_ocr_with_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(tmp_path, vision=True)
    _patch_ocr(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "quota exhausted"})

    vision_client = OpenAICompatibleClient.for_vision(settings, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(OpenAICompatibleClient, "for_vision", lambda s, transport=None: vision_client)

    result = capture_focus(settings, _PNG, "auto", "")
    assert result["ok"] is True
    assert result["source"] == "ocr"
    assert result["fallback"] is True
    assert any("视觉模型识别失败" in warning and "回退本地 OCR" in warning for warning in result["warnings"])


def test_empty_ocr_text_reports_readable_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(tmp_path, vision=False)
    _patch_ocr(monkeypatch, text="", error="没认出画面里的文字，请框紧一点、换一张，或改用笔记选区")
    result = capture_focus(settings, _PNG, "ocr", "")
    assert result["ok"] is False
    assert result["text"] == ""
    assert result["source"] == "none"
    assert "没认出画面里的文字" in result["error"]


def test_ocr_engine_unavailable_reports_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(tmp_path, vision=False)

    class DownOcr:
        error = "OCR 引擎不可用"

        @property
        def available(self) -> bool:
            return False

        def run(self, path: str):
            return "", [], 0.0, self.error

    monkeypatch.setattr("classmate.focus_capture._ocr_runner", lambda: DownOcr())
    result = capture_focus(settings, _PNG, "ocr", "")
    assert result["ok"] is False
    assert "OCR 引擎不可用" in result["error"]
