"""Note read-view normalization and figure/asset delivery for the classroom."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast import create_app
from classmate.config import Settings
from classmate.core import Database, NotFoundError, ValidationError
from classmate.library import resolve_run_asset

TOKEN = "note-assets-token"


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    elif isinstance(payload, bytes):
        path.write_bytes(payload)
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _fixture(tmp_path: Path) -> tuple[Settings, Path]:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    run = settings.data_dir / "videos" / "run_assets"
    _write(run / "timeline.json", {"title": "结构体 tag", "duration": 120.0, "sections": []})
    _write(run / "run.json", {"status": "completed"})
    _write(
        run / "note.md",
        "# 结构体 tag\n\n```go\npackage main\n```\n![](figures/code_01.png)\n\n"
        "运行结果：\n\n```text\n{\"Age\":24}\n```\n\n![](figures/run_01.png)\n\n## 2. 下一节\n\n正文。\n",
    )
    _write(run / "figures" / "code_01.png", b"\x89PNG\r\n\x1a\ncode")
    _write(run / "figures" / "run_01.png", b"\x89PNG\r\n\x1a\nrun")
    _write(settings.data_dir / "secret.png", b"secret")
    return settings, run


def test_note_api_normalizes_duplicate_example_and_result(tmp_path: Path):
    settings, _ = _fixture(tmp_path)
    app = create_app(settings, Database(settings.data_dir / "classmate.db"), token=TOKEN, auto_import=False)
    with TestClient(app) as client:
        res = client.get("/api/v1/notes/run_assets", headers={"X-ClassMate-Token": TOKEN})
    assert res.status_code == 200
    markdown = res.json()["markdown"]
    assert "```go" in markdown
    assert "figures/code_01.png" not in markdown
    assert "figures/run_01.png" in markdown
    assert "{\"Age\":24}" not in markdown


def test_asset_route_accepts_header_and_query_token(tmp_path: Path):
    settings, _ = _fixture(tmp_path)
    app = create_app(settings, Database(settings.data_dir / "classmate.db"), token=TOKEN, auto_import=False)
    with TestClient(app) as client:
        by_header = client.get(
            "/api/v1/runs/run_assets/assets/figures/run_01.png",
            headers={"X-ClassMate-Token": TOKEN},
        )
        assert by_header.status_code == 200
        assert by_header.headers["content-type"].startswith("image/png")
        assert by_header.content == b"\x89PNG\r\n\x1a\nrun"
        by_query = client.get(f"/api/v1/runs/run_assets/assets/figures/run_01.png?token={TOKEN}")
        assert by_query.status_code == 200
        assert by_query.content == by_header.content
        assert client.get("/api/v1/runs/run_assets/assets/figures/run_01.png").status_code == 401
        # Query-string tokens only unlock asset routes, never ordinary APIs.
        assert client.get(f"/api/v1/notes/run_assets?token={TOKEN}").status_code == 401


def test_asset_resolver_rejects_traversal_and_non_images(tmp_path: Path):
    settings, _ = _fixture(tmp_path)
    with pytest.raises(ValidationError):
        resolve_run_asset(settings, "run_assets", "../secret.png")
    with pytest.raises(ValidationError):
        resolve_run_asset(settings, "../run_assets", "figures/run_01.png")
    with pytest.raises(NotFoundError):
        resolve_run_asset(settings, "run_assets", "note.md")
    with pytest.raises(NotFoundError):
        resolve_run_asset(settings, "missing", "figures/run_01.png")