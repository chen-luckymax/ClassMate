from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.config import Settings
from classmate.orchestrator import Orchestrator
from classmate.profile import DEFAULT_PROFILE
from classmate.utils import atomic_write_json
from scripts.make_fixture import make_fixture


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    base = ROOT / "artifacts" / "live_smoke"
    fixture = make_fixture(base / "fixture", duration=16, fps=1)
    project = base / "project"
    project.mkdir(parents=True, exist_ok=True)
    atomic_write_json(project / "learner.json", DEFAULT_PROFILE)
    settings = Settings.from_env(overrides={
        "root": project,
        "data_dir": base / "data",
        "enable_llm_ocr_review": False,
        "enable_vision": False,
        "section_target_seconds": 20,
        "max_section_seconds": 30,
    })
    if not settings.llm_configured:
        print("LLM not configured. Set CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY first.", file=sys.stderr)
        return 2
    print(f"Using text model: {settings.text_model}")
    print(f"Base URL host: {settings.llm_base_url.split('/')[2] if '://' in settings.llm_base_url else settings.llm_base_url}")
    orch = Orchestrator(settings, progress=lambda m, p: print(f"[{p*100:5.1f}%] {m}", file=sys.stderr, flush=True))
    try:
        result = orch.run(fixture["video"], subtitle_path=fixture["subtitle"], run_id="live_smoke")
    finally:
        orch.close()
    note = Path(result.note_path).read_text(encoding="utf-8")
    report = json.loads(Path(result.report_path).read_text(encoding="utf-8"))
    print(json.dumps({
        "run_id": result.run_id,
        "note": result.note_path,
        "report": result.report_path,
        "critic": report.get("critic"),
        "warnings": result.warnings,
        "note_excerpt": note[:1800],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
