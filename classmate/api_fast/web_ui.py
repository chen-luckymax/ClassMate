"""Serve the built React SPA from the local API with loopback token injection."""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import Request, Response
from fastapi.responses import FileResponse, HTMLResponse

from ..config import Settings
from .http import error_response


def web_dist_dir(settings: Settings) -> Path:
    """Return the built SPA directory; tests/temp roots simply have none."""
    override = os.environ.get("CLASSMATE_WEB_DIST", "").strip()
    if override:
        return Path(override).expanduser()
    root = getattr(settings, "root", None)
    if root is None:
        return Path("web") / "dist"
    return Path(root) / "web" / "dist"


def inject_web_token(index_html: str, token: str) -> str:
    """Embed the loopback API token before the app bundle reads it."""
    safe = json.dumps(token or "").replace("<", "\\u003c").replace(">", "\\u003e")
    script = f"<script>window.__CLASSMATE_TOKEN__={safe};</script>"
    if "</head>" in index_html:
        return index_html.replace("</head>", script + "</head>", 1)
    return script + index_html


def spa_response(request: Request, settings: Settings, token: str, path: str) -> Response | None:
    """Serve the built React SPA for non-API GET paths that fell through to 404."""
    root = web_dist_dir(settings).resolve()
    index = root / "index.html"
    if not index.is_file():
        return error_response(
            request,
            404,
            "ui_not_built",
            "前端还没构建：请在 web 目录运行 npm run build",
        )
    full_path = path.lstrip("/")
    if full_path:
        candidate = (root / full_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return error_response(request, 404, "not_found", "资源不存在")
        if candidate.is_file():
            return FileResponse(candidate)
        if "." in Path(full_path).name:
            return error_response(request, 404, "not_found", "资源不存在")
    html = inject_web_token(index.read_text(encoding="utf-8"), token)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})