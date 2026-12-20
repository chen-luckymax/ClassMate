"""Export the FastAPI OpenAPI schema to web/src/shared/api/generated/openapi.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.api_fast import create_app
from classmate.config import Settings


def main() -> None:
    root = ROOT
    out = root / "web" / "src" / "shared" / "api" / "generated" / "openapi.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    app = create_app(Settings(root=root, data_dir=root / "data"), token="openapi-export", auto_import=False)
    schema = app.openapi()
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(root)} ({len(schema.get('paths', {}))} paths)")


if __name__ == "__main__":
    main()