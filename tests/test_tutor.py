import json
from pathlib import Path
from types import SimpleNamespace

from classmate import tutor


def _seed(path: Path) -> None:
    (path / "sections.json").write_text(
        json.dumps(
            [
                {
                    "id": "s1",
                    "start": 0,
                    "end": 60,
                    "title": "结构体 tag",
                    "cues": [
                        {"start": 0, "end": 10, "text": "我们给 Age 加一个 json 标签"},
                        {"start": 10, "end": 20, "text": "省略掉空值用的是 omitempty"},
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (path / "timeline.json").write_text(
        json.dumps({"title": "8小时带你快速入门Go语言 p17"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (path / "note.md").write_text("## 用 omitempty 丢掉空值\nAge 为 0 时字段不输出。", encoding="utf-8")


def test_build_prompt_includes_nearby_captions_and_note(tmp_path: Path):
    _seed(tmp_path)
    prompt = tutor.build_prompt(
        tmp_path,
        {"title": "Go p17"},
        12.0,
        "笔记正文",
        "为什么不用指针",
        learner_excerpt="喜欢先看例子",
    )
    assert "00:00–00:20" in prompt
    assert "omitempty" in prompt
    assert "笔记正文" in prompt
    assert "喜欢先看例子" in prompt
    assert prompt.endswith("学生问题：为什么不用指针")


class _FakeClient:
    def __init__(self):
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return "大白话回答"

    def close(self):
        raise AssertionError("外部传入的 client 不应被关闭")


def test_answer_question_keeps_history_and_does_not_touch_note(tmp_path: Path):
    _seed(tmp_path)
    note_before = (tmp_path / "note.md").read_text(encoding="utf-8")
    client = _FakeClient()
    answer = tutor.answer_question(
        SimpleNamespace(llm_configured=True),
        work_dir=tmp_path,
        timeline={"title": "Go p17"},
        playhead=12.0,
        question="这里为什么用 omitempty",
        note_text="当前笔记",
        history=[
            {"role": "user", "content": "上一问"},
            {"role": "assistant", "content": "上一答"},
        ],
        client=client,
    )
    assert answer == "大白话回答"
    messages, _kwargs = client.calls[0]
    assert messages[0]["role"] == "system"
    assert [m["role"] for m in messages[1:-1]] == ["user", "assistant"]
    assert "当前笔记" in messages[-1]["content"]
    assert (tmp_path / "note.md").read_text(encoding="utf-8") == note_before


def test_answer_question_requires_configured_model(tmp_path: Path):
    _seed(tmp_path)
    try:
        tutor.answer_question(
            SimpleNamespace(llm_configured=False),
            work_dir=tmp_path,
            timeline={"title": "Go p17"},
            playhead=12.0,
            question="问一下",
        )
    except RuntimeError as exc:
        assert "还没配置文本模型" in str(exc)
    else:
        raise AssertionError("应当提示未配置模型")