from __future__ import annotations

from pathlib import Path

from classmate import live
from classmate.config import Settings


class FakeClient:
    """Small stand-in so the test proves wiring, not a provider's uptime."""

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
    return Settings(
        data_dir=tmp_path,
        llm_base_url="http://example/v1",
        llm_api_key="k",
        text_model="fake",
        render_figures=False,
    )


def _write_chunks(out: Path, count: int = 2) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for index in range(1, count + 1):
        (out / f"chunk_{index:02d}_1200{index:02d}.txt").write_text(
            f"第 {index} 段：Go 的 for 循环分三段，开头写一次，中间判断，结尾更新。" * 8,
            encoding="utf-8",
        )


def test_build_note_from_chunks_uses_plain_prompt(tmp_path):
    out = tmp_path / "live"
    _write_chunks(out)
    client = FakeClient("# Go 课堂笔记\n\n## 1. 三段式 for\n\n```go\nfor i := 0; i < 3; i++ {}\n```\n\n## 易错点\n\n分号写错。\n\n## 练习\n\n打印 1 到 10。\n")

    result = live.build_note(
        out_dir=out,
        settings=_settings(tmp_path),
        subject="Go",
        client=client,
        export_docx=False,
    )

    assert result["ok"] is True
    note = (out / "note.md").read_text(encoding="utf-8")
    assert note.startswith("# Go\n")
    assert len(client.calls) == 1
    system = client.calls[0][0]["content"]
    user = client.calls[0][1]["content"]
    assert "刚上完这节课" in system
    assert "课程：Go" in user
    assert "第 2 段" in user
    # The old crash was a TypeError from passing transcript= to a section prompt.
    # If this test reaches the assertions, that call signature is fixed.


def test_build_note_refuses_empty_transcript(tmp_path):
    out = tmp_path / "live"
    out.mkdir()
    result = live.build_note(out_dir=out, settings=_settings(tmp_path), subject="Go", client=FakeClient("x"), export_docx=False)
    assert result["ok"] is False
    assert "太少" in result["error"]


def test_build_note_feeds_profile_and_standing_rules(tmp_path, monkeypatch):
    """The live path used to pass learner={} and style_context=""."""
    out = tmp_path / "live"
    _write_chunks(out)
    monkeypatch.setattr(
        live,
        "_load_learner",
        lambda settings: {"known_languages": ["python"], "level": "中级"},
    )
    monkeypatch.setattr(
        live,
        "_load_style_context",
        lambda settings, learner, hint="": "【长期规则】先给能跑的例子，再解释为什么。",
    )
    client = FakeClient(
        "# Go 课堂笔记\n\n## 1. 三段式 for\n\n```go\nfor i := 0; i < 3; i++ {}\n```\n\n## 易错点\n\n分号写错。\n\n## 练习\n\n打印 1 到 10。\n"
    )

    result = live.build_note(
        out_dir=out,
        settings=_settings(tmp_path),
        subject="Go",
        client=client,
        export_docx=False,
    )

    assert result["ok"] is True
    user = client.calls[0][1]["content"]
    assert "已会语言：python" in user
    assert "先给能跑的例子，再解释为什么" in user


def test_build_note_accepts_an_explicit_learner(tmp_path):
    out = tmp_path / "live"
    _write_chunks(out)
    client = FakeClient("# Go\n\n## 1. x\n\n```go\nfor i := 0; i < 3; i++ {}\n```\n\n## 易错点\ny\n\n## 练习\nz\n")
    live.build_note(
        out_dir=out,
        settings=_settings(tmp_path),
        subject="Go",
        client=client,
        export_docx=False,
        learner={"known_languages": ["go"]},
        style_context="用中文短句",
    )
    user = client.calls[0][1]["content"]
    assert "已会语言：go" in user
    assert "用中文短句" in user


def test_explain_last_appends_patch_to_note(tmp_path):
    out = tmp_path / "live"
    _write_chunks(out)
    (out / "note.md").write_text("# Go 课堂笔记\n\n## 1. 三段式\n", encoding="utf-8")
    client = FakeClient("**一句话**\ni++ 是每轮加一。\n\n**例子**\nfor i := 0; i < 3; i++ {}\n\n**容易踩的坑**\n写成 i-- 会死循环。\n\n**补丁**\n三段式：开头、判断、结尾。\n")

    result = live.explain_last(
        out_dir=out,
        settings=_settings(tmp_path),
        question="i++ 是什么",
        subject="Go",
        client=client,
    )

    assert result["ok"] is True
    patches = (out / "patches.md").read_text(encoding="utf-8")
    note = (out / "note.md").read_text(encoding="utf-8")
    assert "i++ 是什么" in patches
    assert "i++ 是每轮加一" in patches
    assert live.PATCH_MARKER in note
    assert "i++ 是每轮加一" in note


def test_stop_requested_reads_file(tmp_path):
    stop = tmp_path / "STOP"
    assert live.stop_requested(stop) is False
    stop.write_text("stop", encoding="utf-8")
    assert live.stop_requested(stop) is True
