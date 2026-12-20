"""Focus coexistence and honest degradation for the web classroom.

Locks two rules from P0-3:

* Screenshot text and circled excerpts are merged into ``focus_text`` as
  separate labeled blocks; both reach the model prompt instead of one
  overwriting the other.
* When the configured model cannot answer, the result is honestly flagged
  ``degraded`` with a scaffold fallback, rather than pretending a model
  answer was produced.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from classmate.config import Settings
from classmate.core import Database
from classmate.tutor import TutorService

NOTE_MD = """## 第一节 结构体转 JSON
json.Marshal 把 User 结构体压成一串 JSON 字节，第二个返回值是出错信息。

## 第二节 字段标签
字段后面的反引号标签控制字段名、是否隐藏和空值是否显示。
"""

CUES = [
    {"start": 0, "end": 60, "text": "我们把 User 结构体交给 json.Marshal 转成 JSON", "section_title": "第一节 结构体转 JSON"},
    {"start": 60, "end": 120, "text": "字段标签可以控制字段名和空值显示", "section_title": "第二节 字段标签"},
]


def _settings_db(tmp_path: Path) -> tuple[Settings, Database]:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    assert db.initialize() == Database.supported_version()
    return settings, db


def _seed_run(tmp_path: Path, media_id: str) -> None:
    run_dir = tmp_path / "data" / "videos" / media_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "note.md").write_text(NOTE_MD, encoding="utf-8")
    (run_dir / "subtitle.json").write_text(
        json.dumps({"cues": CUES}, ensure_ascii=False), encoding="utf-8"
    )


class _RecordingGenerator:
    """Records prompts and returns a fixed model answer (or an empty failure)."""

    def __init__(self, answer: str = "模型讲解：omitempty 表示空值时不输出这个字段。"):
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answer


def test_screenshot_and_excerpt_blocks_both_reach_model(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "coexist_run"
    _seed_run(tmp_path, media_id)

    generator = _RecordingGenerator()
    tutor = TutorService(db, settings=settings, generator=generator)
    focus_text = (
        "【截图】字段标签可以控制字段名和空值显示\n"
        "【划词1】我们把 User 结构体交给 json.Marshal 转成 JSON"
    )

    result = tutor.explain(
        "这两段分别在讲什么？",
        media_id=media_id,
        playhead=10.0,
        focus_text=focus_text,
    )

    assert result["mode"] == "model"
    assert result["degraded"] is False
    assert generator.prompts, "generator must have been called"
    prompt = generator.prompts[0]
    # Both sources survive the merge into the model prompt; neither drops the other.
    assert "【截图】字段标签可以控制字段名和空值显示" in prompt
    assert "【划词1】我们把 User 结构体交给 json.Marshal 转成 JSON" in prompt


def test_model_failure_is_flagged_degraded_with_scaffold_fallback(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "degraded_run"
    _seed_run(tmp_path, media_id)

    # An empty model answer makes the model path fail; the tutor must fall back
    # to the deterministic scaffold and mark the turn as degraded honestly.
    generator = _RecordingGenerator(answer="")
    tutor = TutorService(db, settings=settings, generator=generator)

    result = tutor.explain(
        "这一段在干嘛？",
        media_id=media_id,
        playhead=10.0,
        focus_text="【截图】字段标签控制字段名",
    )

    assert result["degraded"] is True
    assert result["mode"] == "scaffold"
    assert result["answer"], "fallback answer must not be empty"
