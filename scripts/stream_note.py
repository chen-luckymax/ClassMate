"""Generate the note with a streaming request.

Why this exists: the non-streaming call can sit for many minutes on a long
structured answer, and the caller sees nothing — indistinguishable from a hang.
Streaming returns the first token in seconds, lets the CLI print progress, and
turns a dead-looking request into visible work.

Also raises the output ceiling: the old default of 2500 tokens is not enough for
three code blocks plus commentary, and truncation shows up as a half-written note.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from classmate.config import Settings  # noqa: E402
from classmate.prompts import plain_note_user_prompt  # noqa: E402
from classmate.scenarios import scenario_for  # noqa: E402
from classmate.utils import atomic_write_text  # noqa: E402


def stream_chat(
    *,
    settings: Settings,
    system: str,
    user: str,
    max_tokens: int = 6000,
    temperature: float = 0.3,
    on_delta=None,
) -> tuple[str, dict]:
    base = settings.llm_base_url.rstrip("/")
    url = base + ("/chat/completions" if base.endswith(tuple(f"/v{i}" for i in range(1, 10))) else "/v1/chat/completions")
    payload = {
        "model": settings.text_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }
    headers = {"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"}
    parts: list[str] = []
    usage: dict = {}
    # read=300: a long generation may pause between chunks, but 5 minutes of
    # silence means the connection is dead, not that the model is thinking.
    timeout = httpx.Timeout(connect=20.0, read=300.0, write=30.0, pool=20.0)
    with httpx.Client(timeout=timeout) as client:
        with client.stream("POST", url, headers=headers, json=payload) as response:
            if response.status_code >= 400:
                body = response.read().decode("utf-8", "ignore")
                raise RuntimeError(f"LLM HTTP {response.status_code}: {body[:500]}")
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk.get("usage"), dict):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content") or ""
                    if piece:
                        parts.append(piece)
                        if on_delta:
                            on_delta(piece)
    return "".join(parts), usage


def main(source_dir: str, out_dir: str, title: str = "", scenario: str = "") -> int:
    src = Path(source_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    data = json.loads((src / "subtitle.json").read_text(encoding="utf-8"))
    cues = data.get("cues", [])
    transcript = "\n".join(c["text"].strip() for c in cues if c.get("text", "").strip())
    duration = float(cues[-1]["end"]) if cues else 0.0
    print(f"字幕 {len(transcript)} 字 / {duration:.0f} 秒", flush=True)

    settings = Settings.from_env(overrides={"note_scenario": scenario} if scenario else None)
    document = scenario_for(settings)
    header = title or "Go 语言 for 循环"
    user = plain_note_user_prompt(
        video_title=header,
        transcript=transcript,
        duration_label=f"约 {duration / 60:.0f} 分钟",
        learner=None,
        closing_line=document.closing_line,
    )

    started = time.time()
    collected: list[str] = []
    last_print = [0.0]

    def on_delta(piece: str) -> None:
        collected.append(piece)
        now = time.time()
        if now - last_print[0] > 5:
            last_print[0] = now
            print(f"  已生成 {sum(len(p) for p in collected)} 字 / {now - started:.0f}s", flush=True)

    text, usage = stream_chat(
        settings=settings,
        system=document.system_prompt.replace("{这节课在讲什么}", header),
        user=user,
        on_delta=on_delta,
    )
    elapsed = time.time() - started
    print(f"\n完成 {len(text)} 字 / {elapsed:.0f}s / usage={usage}", flush=True)

    note_path = out / "note.md"
    atomic_write_text(note_path, text)

    from classmate.docx_export import note_to_docx
    from classmate.figures import render_note_figures

    figures = render_note_figures(note_path, out)
    print("图", [p.name for p in figures], flush=True)
    docx_path = note_to_docx(note_path, out / "note.docx")
    print("docx", docx_path.stat().st_size, "bytes", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
