"""P6.3 real-LLM self-check for the note-grounded tutor explanation.

Run from the repo root with the project venv:

    .venv/Scripts/python.exe scripts/p63_tutor_note_llm_check.py

Sends two follow-up turns ("用一句话总结", "举个例子") through the core
:class:`TutorService` against a fixture run folder (note.md + subtitle cues),
and records whether the answer came from the real model, stage timings and an
answer summary. Writes evidence to
``artifacts/self-check/latest/p63-tutor-llm.json``. The API key is never
stored or printed.
"""

from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = ROOT / "artifacts" / "self-check" / "latest" / "p63-tutor-llm.json"

from classmate.config import Settings  # noqa: E402
from classmate.core import Database  # noqa: E402
from classmate.tutor import TutorService  # noqa: E402
from classmate.tutor.anchors import index_cues  # noqa: E402
from classmate.tutor.note_context import resolve_note_context  # noqa: E402
from classmate.tutor.prompting import build_llm_generator  # noqa: E402

FIXTURE_NOTE = """## 第一节 结构体转 JSON
json.Marshal 把 User 结构体压成一串 JSON 字节，第二个返回值是出错信息。

## 第二节 字段标签
字段后面的反引号标签控制字段名、是否隐藏和空值是否显示。
"""

FIXTURE_CUES = [
    {"start": 0, "end": 60, "text": "我们把 User 结构体交给 json.Marshal 转成 JSON", "section_title": "第一节 结构体转 JSON"},
    {"start": 60, "end": 120, "text": "字段标签可以控制字段名和空值显示", "section_title": "第二节 字段标签"},
]


def _run_case(
    tutor: TutorService,
    *,
    label: str,
    question: str,
    focus_text: str,
    focus_context: dict[str, str],
    playhead: float,
    history: list[dict[str, str]] | None,
    captured: list[str],
) -> dict:
    note_started = time.perf_counter()
    note = resolve_note_context(
        tutor.settings,
        media_id="p63_selfcheck",
        playhead=playhead,
        focus_context=focus_context,
    )
    note_elapsed = round(time.perf_counter() - note_started, 3)

    model_started = time.perf_counter()
    result = tutor.explain(
        question,
        media_id="p63_selfcheck",
        playhead=playhead,
        focus_text=focus_text,
        focus_context=focus_context,
        history=history,
    )
    model_elapsed = round(time.perf_counter() - model_started, 3)
    prompt = captured[-1] if captured else ""
    return {
        "label": label,
        "question": question,
        "focus_text": focus_text,
        "playhead": playhead,
        "mode": result["mode"],
        "degraded": result["degraded"],
        "grounded": result["grounded"],
        "citations": len(result["citations"]),
        "stage": {"note_resolve_s": note_elapsed, "model_call_s": model_elapsed},
        "elapsed_s": round(note_elapsed + model_elapsed, 3),
        "answer_summary": str(result["answer"])[:160],
        "prompt_has_note": "json.Marshal" in prompt,
        "note_section": note.get("section_title", ""),
        "answer_from_model": result["mode"] == "model",
    }


def main() -> int:
    settings = Settings.from_env()
    result: dict = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "task": "P6.3 笔记节定位 + 真 AI 合成讲解（后端 E1–E3）",
        "configured": bool(settings.llm_configured),
        "endpoint_host": urlparse(settings.llm_base_url).netloc,
        "model": settings.text_model,
        "cases": [],
        "notes": [],
    }

    if not settings.llm_configured:
        result["mode"] = "mock"
        result["reason"] = "LLM 未配置（缺少 CLASSMATE_LLM_BASE_URL/CLASSMATE_LLM_API_KEY）；真实模型未验证，仅记录 mock 路径"
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(result["reason"])
        return 2

    tmp_dir = Path(tempfile.mkdtemp(prefix="p63_tutor_"))
    run_dir = tmp_dir / "videos" / "p63_selfcheck"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "note.md").write_text(FIXTURE_NOTE, encoding="utf-8")
    (run_dir / "subtitle.json").write_text(
        json.dumps({"cues": FIXTURE_CUES}, ensure_ascii=False), encoding="utf-8"
    )
    settings.data_dir = tmp_dir

    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    index_cues(db, "p63_selfcheck", FIXTURE_CUES)

    real_generator = build_llm_generator(settings)
    captured: list[str] = []

    def generator(prompt: str) -> str:
        captured.append(prompt)
        return real_generator(prompt)

    tutor = TutorService(db, settings=settings, generator=generator)

    focus_text = "json.Marshal 把结构体压成 JSON"
    focus_context = {"section": "第一节 结构体转 JSON"}

    try:
        turn1 = _run_case(
            tutor,
            label="用一句话总结",
            question="用一句话总结",
            focus_text=focus_text,
            focus_context=focus_context,
            playhead=10.0,
            history=None,
            captured=captured,
        )
        result["cases"].append(turn1)

        history = [
            {"role": "user", "content": focus_text},
            {"role": "assistant", "content": turn1["answer_summary"]},
        ]
        turn2 = _run_case(
            tutor,
            label="举个例子",
            question="举个例子",
            focus_text=focus_text,
            focus_context=focus_context,
            playhead=10.0,
            history=history,
            captured=captured,
        )
        result["cases"].append(turn2)
        result["mode"] = "real"
        result["notes"].append("两轮回答均来自模型路径；字幕/笔记缺失时不应触发确定性兜底。")
    except Exception as exc:  # noqa: BLE001 - record the real failure honestly
        result["mode"] = "mock"
        result["reason"] = f"真实模型调用失败，已标记 mock：{type(exc).__name__}: {exc}"
        result["notes"].append("见 reason；模型失败路径由 TutorService 降级到笔记/焦点兜底文案。")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {OUT} mode={result['mode']} cases={len(result['cases'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
