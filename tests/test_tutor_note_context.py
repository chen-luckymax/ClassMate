"""P6.3: note-context grounding, follow-up handling and guard non-overkill.

Covers the backend explanation batch (E1–E3):
- note-only turn (no subtitles) still answers from the note section + model;
- subtitle-only turn (no note) keeps the evidence-grounded path;
- fully empty turn falls back to the deterministic honesty copy, not the model;
- the output guard must not kill a valid focus/note answer for lacking a timecode;
- follow-up command phrases ("请用一句话直答", "举个例子", ...) are not fed to
  subtitle retrieval as the search subject;
- the current note section is located by playhead / focus_context section info.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from classmate.config import Settings
from classmate.core import Database
from classmate.tutor import TutorService
from classmate.tutor.anchors import index_cues
from classmate.tutor.note_context import (
    is_followup_command_only,
    resolve_note_context,
    strip_followup_commands,
)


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


def _seed_run(tmp_path: Path, media_id: str, *, note_md: str = NOTE_MD, cues: list[dict[str, Any]] | None = CUES) -> Path:
    run_dir = tmp_path / "data" / "videos" / media_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "note.md").write_text(note_md, encoding="utf-8")
    if cues is not None:
        (run_dir / "subtitle.json").write_text(
            json.dumps({"cues": cues}, ensure_ascii=False), encoding="utf-8"
        )
    return run_dir


class _FakeGenerator:
    """Records prompts and returns a fixed model answer."""

    def __init__(self, answer: str = "模型讲解：omitempty 表示空值时不输出这个字段。"):
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answer


def test_note_only_turn_answers_from_model_without_subtitle_refusal(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "note_only_run"
    _seed_run(tmp_path, media_id, cues=None)

    generator = _FakeGenerator()
    tutor = TutorService(db, settings=settings, generator=generator)
    result = tutor.explain(
        "这一段在干嘛？",
        media_id=media_id,
        playhead=10.0,
        focus_text="json.Marshal 把结构体压成 JSON",
    )

    assert result["mode"] == "model"
    assert result["degraded"] is False
    assert result["answer"] == generator.answer
    # The note section reached the model alongside the focus snippet.
    assert generator.prompts, "generator must have been called"
    prompt = generator.prompts[0]
    assert "json.Marshal" in prompt
    assert "结构体" in prompt
    # No missing-evidence refusal when a note exists.
    assert "相关的证据" not in result["answer"]
    assert "没找到" not in result["answer"]


def test_subtitle_only_turn_without_note_keeps_evidence_path(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "cue_only_run"
    _seed_run(tmp_path, media_id, note_md="", cues=CUES)
    index_cues(db, media_id, CUES)

    generator = _FakeGenerator("按字幕，json.Marshal 把结构体转成 JSON [00:00]。")
    tutor = TutorService(db, settings=settings, generator=generator)
    result = tutor.explain(
        "json.Marshal 是做什么的？",
        media_id=media_id,
        playhead=10.0,
    )

    # Pure subtitle question still cites a matching cue.
    assert result["mode"] == "model"
    assert result["citations"], "subtitle-only answer should cite a matched cue"
    assert result["answer"] == generator.answer


def test_completely_empty_turn_does_not_call_model(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    generator = _FakeGenerator()
    tutor = TutorService(db, settings=settings, generator=generator)

    result = tutor.explain("明天天气怎么样？")

    assert generator.prompts == [], "no material: model must not be invoked"
    assert result["mode"] == "scaffold"
    assert result["grounded"] is False
    assert result["citations"] == []
    # The honesty copy still says plainly the course did not cover it.
    assert "不能装懂" in result["answer"]


def test_guard_does_not_kill_valid_focus_answer_without_timecode(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "guard_run"
    _seed_run(tmp_path, media_id, cues=None)

    generator = _FakeGenerator("圈出的这行是在给 Age 字段打 json 标签，方便序列化成 JSON。")
    tutor = TutorService(db, settings=settings, generator=generator)
    result = tutor.explain(
        "这段在干嘛？",
        media_id=media_id,
        focus_text="Age int `json:\"age\"`",
    )

    # No [mm:ss] in the answer, but focus/note grounded answers must pass the guard.
    assert result["mode"] == "model"
    assert result["degraded"] is False
    assert result["answer"] == generator.answer
    assert "[" not in result["answer"]


def test_followup_command_phrase_is_not_search_subject(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "followup_run"
    _seed_run(tmp_path, media_id, cues=CUES)
    index_cues(db, media_id, CUES)

    generator = _FakeGenerator("一句话：omitempty 让空值字段不出现在 JSON 里。")
    tutor = TutorService(db, settings=settings, generator=generator)
    result = tutor.explain(
        "请用一句话直答",
        media_id=media_id,
        playhead=10.0,
        focus_text="omitempty 省略空值字段",
        focus_context={"section": "第一节 结构体转 JSON"},
    )

    # The command itself was not turned into a subtitle query: the answer still
    # comes from the model, grounded on the focus snippet, not a cue match to
    # "请用一句话直答".
    assert result["mode"] == "model"
    prompt = generator.prompts[0]
    assert "omitempty" in prompt
    assert "第一节 结构体转 JSON" in prompt
    # Every cited anchor text must share a real topic term with the focus,
    # never the command phrase.
    for anchor in result["anchors"]:
        assert "请用一句话" not in anchor["text"]


def test_section_is_located_by_playhead(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "section_run"
    _seed_run(tmp_path, media_id)
    index_cues(db, media_id, CUES)

    generator = _FakeGenerator("讲的是结构体转 JSON 这一节。")
    tutor = TutorService(db, settings=settings, generator=generator)
    result = tutor.explain(
        "这一节讲什么？",
        media_id=media_id,
        playhead=10.0,
    )

    prompt = generator.prompts[0]
    # First section body reached the model; second section body did not leak in.
    assert "json.Marshal" in prompt
    assert "反引号标签" not in prompt


def test_focus_context_section_id_title_overrides_playhead(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "section_ctx_run"
    _seed_run(tmp_path, media_id)
    index_cues(db, media_id, CUES)

    by_title = resolve_note_context(
        settings,
        media_id=media_id,
        playhead=10.0,
        focus_context={"section_title": "第二节 字段标签"},
    )
    assert by_title["has_note"] is True
    assert "字段标签" in by_title["section_title"]
    assert "反引号标签" in by_title["note_context"]
    assert "json.Marshal" not in by_title["note_context"]

    by_start = resolve_note_context(
        settings,
        media_id=media_id,
        playhead=10.0,
        focus_context={"section_start": 60.0, "section_end": 120.0},
    )
    assert "反引号标签" in by_start["note_context"]

    by_id = resolve_note_context(
        settings,
        media_id=media_id,
        playhead=10.0,
        focus_context={"section_id": by_start["section_id"]},
    )
    assert by_id["section_id"] == by_start["section_id"]
    assert "反引号标签" in by_id["note_context"]


def test_note_fallback_when_model_missing(tmp_path: Path):
    settings, db = _settings_db(tmp_path)
    media_id = "note_fallback_run"
    _seed_run(tmp_path, media_id, cues=None)

    tutor = TutorService(db, settings=settings, generator=None)
    result = tutor.explain(
        "举个例子",
        media_id=media_id,
        playhead=10.0,
        focus_text="",
    )

    # No model: deterministic note-grounded fallback with a clear message.
    assert result["mode"] == "scaffold"
    assert result["grounded"] is True
    assert "笔记" in result["answer"]
    assert "模型暂时没能回答" in result["answer"]


def test_strip_followup_commands_keeps_topic():
    assert strip_followup_commands("请用一句话直答") == ""
    assert is_followup_command_only("举个例子") is True
    assert "omitempty" in strip_followup_commands("omitempty 什么时候用？")
    assert is_followup_command_only("为什么这样做") is True


def test_legacy_build_prompt_carries_focus_context_and_no_failure_copy(tmp_path: Path):
    from classmate import tutor

    run_dir = _seed_run(tmp_path, "legacy_run")
    prompt = tutor.build_prompt(
        run_dir,
        {"title": "Go p18"},
        10.0,
        "学生当前的笔记内容",
        "为什么这样？",
        focus_text="json.Marshal 打包结构体",
        focus_context={"kind": "code", "section": "第一节 结构体转 JSON", "timecode": "00:10"},
    )
    assert "json.Marshal" in prompt
    assert "第一节 结构体转 JSON" in prompt
    assert "类型：code" in prompt
    assert "定位失败" not in prompt
    assert "不要因为没定位到字幕就拒答" in prompt
