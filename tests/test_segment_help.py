from __future__ import annotations

import json
from pathlib import Path

from classmate import segment_help
from classmate.config import Settings


class FakeClient:
    def __init__(self, answer: str):
        self.answer = answer
        self.calls: list[list[dict]] = []
        self.spent_cny = 0.0

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        return self.answer

    def close(self):
        pass


def _settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, llm_base_url="http://example/v1", llm_api_key="k", text_model="fake")


def _seed(work: Path, *, with_note: bool = True) -> None:
    work.mkdir(parents=True, exist_ok=True)
    sections = [
        {
            "id": "s1",
            "index": 1,
            "start": 0,
            "end": 60,
            "title_hint": "数组越界",
            "cues": [
                {"start": 0, "end": 8, "text": "先看一个长度为三的数组"},
                {"start": 8, "end": 16, "text": "访问下标三会越界"},
                {"start": 16, "end": 24, "text": "运行时会 panic: index out of range"},
                {"start": 24, "end": 32, "text": "Go 在运行期检查边界"},
            ],
        },
        {
            "id": "s2",
            "index": 2,
            "start": 60,
            "end": 120,
            "title_hint": "数组复制",
            "cues": [
                {"start": 60, "end": 70, "text": "把数组赋给另一个变量会复制整个数组"},
                {"start": 70, "end": 80, "text": "改新数组不会影响原数组"},
                {"start": 80, "end": 90, "text": "切片则共享底层数组"},
            ],
        },
    ]
    (work / "sections.json").write_text(json.dumps(sections, ensure_ascii=False), encoding="utf-8")
    (work / "timeline.json").write_text(json.dumps({"title": "Go 数组"}, ensure_ascii=False), encoding="utf-8")
    if with_note:
        (work / "note.md").write_text("# Go 数组\n\n## 1. 数组越界\n", encoding="utf-8")


def test_segment_window_uses_the_section_at_playhead(tmp_path):
    _seed(tmp_path)
    window = segment_help.segment_window(tmp_path, 5)
    assert window["ok"] is True
    assert window["title"] == "数组越界"
    assert "越界" in window["text"]
    assert window["start"] == 0
    assert window["end"] == 32


def test_segment_window_moves_to_next_section(tmp_path):
    _seed(tmp_path)
    window = segment_help.segment_window(tmp_path, 65)
    assert window["ok"] is True
    assert window["title"] == "数组复制"
    assert "复制整个数组" in window["text"]


def test_explain_segment_writes_patch_to_note(tmp_path):
    _seed(tmp_path)
    client = FakeClient("**这一段在讲什么**\n00:00–00:32 讲越界。\n\n**你卡在哪**\n下标从 0 开始。\n\n**一句话**\n长度 3 的数组只有 0/1/2。\n\n**例子**\na[3] 会 panic。\n\n**补丁**\n长度 3 的数组，最大下标是 2。\n")
    result = segment_help.explain_segment(
        work_dir=tmp_path,
        t=5,
        settings=_settings(tmp_path),
        question="为什么是 3",
        client=client,
    )

    assert result["ok"] is True
    patches = (tmp_path / "patches.md").read_text(encoding="utf-8")
    note = (tmp_path / "note.md").read_text(encoding="utf-8")
    assert "为什么是 3" in patches
    assert "最大下标是 2" in patches
    assert "我卡住的地方" in note
    assert "最大下标是 2" in note
    assert "00:00–00:32" in result["segment"]["start"] + "–" + result["segment"]["end"]
    user = client.calls[0][1]["content"]
    assert "这一段范围：00:00–00:32" in user
    assert "为什么是 3" in user


def test_explain_segment_without_sections_is_a_clear_error(tmp_path):
    result = segment_help.explain_segment(
        work_dir=tmp_path,
        t=5,
        settings=_settings(tmp_path),
        client=FakeClient("x"),
    )
    assert result["ok"] is False
    assert "sections.json" in result["error"]


def test_explain_segment_without_note_still_writes_patches(tmp_path):
    _seed(tmp_path, with_note=False)
    result = segment_help.explain_segment(
        work_dir=tmp_path,
        t=5,
        settings=_settings(tmp_path),
        client=FakeClient("**补丁**\n最大下标是 2。\n"),
    )
    assert result["ok"] is True
    assert (tmp_path / "patches.md").exists()
    assert not (tmp_path / "note.md").exists()
