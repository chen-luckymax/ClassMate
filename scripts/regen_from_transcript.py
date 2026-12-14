"""Regenerate a note from an existing transcript, skipping download and ASR.

Used when only the writing needs to change: re-running the whole pipeline would
spend three minutes re-transcribing audio that has not moved.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from classmate.config import Settings  # noqa: E402
from classmate.docx_export import note_to_docx  # noqa: E402
from classmate.figures import render_note_figures  # noqa: E402
from classmate.llm import OpenAICompatibleClient  # noqa: E402
from classmate.prompts import plain_note_user_prompt  # noqa: E402
from classmate.scenarios import scenario_for  # noqa: E402
from classmate.utils import atomic_write_text  # noqa: E402


def main(source_dir: str, out_dir: str | None = None, title: str = "", scenario: str = "") -> int:
    src = Path(source_dir)
    out = Path(out_dir) if out_dir else src
    out.mkdir(parents=True, exist_ok=True)

    data = json.loads((src / "subtitle.json").read_text(encoding="utf-8"))
    cues = data.get("cues", [])
    transcript = "\n".join(c["text"].strip() for c in cues if c.get("text", "").strip())
    duration = float(cues[-1]["end"]) if cues else 0.0
    print(f"transcript {len(transcript)} chars, {duration:.0f}s")

    settings = Settings.from_env(overrides={"note_scenario": scenario} if scenario else None)
    document = scenario_for(settings)
    header = title or "Go 语言 for 循环"
    client = OpenAICompatibleClient(settings)
    note = client.chat(
        [
            {"role": "system", "content": document.system_prompt.replace("{这节课在讲什么}", header)},
            {
                "role": "user",
                "content": plain_note_user_prompt(
                    video_title=header,
                    transcript=transcript,
                    duration_label=f"约 {duration / 60:.0f} 分钟",
                    learner=None,
                    closing_line=document.closing_line,
                ),
            },
        ],
    )
    note_path = out / "note.md"
    atomic_write_text(note_path, note)
    print(f"note {len(note)} chars, calls={client.calls}, cost={client.spent_cny:.4f}")

    figures = render_note_figures(note_path, out)
    print("figures", [p.name for p in figures])

    docx_path = note_to_docx(note_path, out / "note.docx")
    print("docx", docx_path, docx_path.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
