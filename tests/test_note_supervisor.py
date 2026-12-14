from __future__ import annotations

from types import SimpleNamespace

from classmate.models import SectionDraft
from classmate.note_supervisor import NoteSupervisor, ensure_compact_images, validate_compact_note
from classmate.profile import DEFAULT_PROFILE
from classmate.teacher import normalize_compact_note


# The note is one section per technique, each with a short block of its own.
VALID = """# Map 课堂笔记

一句话：Map 用 key 找 value，查配置、统计、去重都靠它。

## 1. 建一个 map

什么时候用：要按名字存一组值的时候。

```go
package main

import "fmt"

func main() {
	m := map[string]int{"a": 1}
	fmt.Println(m["a"])
}
```

技巧：字面量能一次写完就别用 make，省一行。

## 2. 取值和判断存在

什么时候用：不确定 key 在不在的时候。

```go
v, ok := m["a"]
if !ok {
	fmt.Println("没有这个 key")
}
```

技巧：只写一个返回值，拿到的是零值，分不清"不存在"和"值就是零"。

## 易错点

nil map 直接写入会 panic，必须先用 make 或字面量初始化。

## 练习

做一个名字到分数的 map，加入两个人，删掉一个，再判断一个不存在的 key。
"""

INVALID = """# Map 课堂笔记

整篇就是一大段话，没有分节，也没有代码，看不出先学哪个后学哪个。
"""


def test_compact_note_contract_passes():
    report = validate_compact_note(VALID, [], DEFAULT_PROFILE)
    assert report["verdict"] == "pass", report
    assert report["checks"]["single_title"] is True
    assert report["checks"]["enough_sections"] is True
    assert report["checks"]["go_example"] is True


def test_compact_note_requires_sections():
    report = validate_compact_note(INVALID, [], DEFAULT_PROFILE)
    assert report["verdict"] == "revise"
    assert any("二级小节" in item or "加粗小节" in item for item in report["issues"])


def test_overlong_block_is_rejected():
    # One 20-line block is exactly the shape that made the note unreadable.
    long_block = "\n".join(f"\tsum += {i}" for i in range(20))
    note = VALID.replace(
        'v, ok := m["a"]\nif !ok {\n\tfmt.Println("没有这个 key")\n}',
        long_block,
    )
    report = validate_compact_note(note, [], DEFAULT_PROFILE)
    assert report["verdict"] == "revise"
    assert any("代码太长" in item for item in report["issues"])


def test_normalize_compact_note_keeps_sections_and_drops_bad_images():
    raw = "# map 笔记\n\n## 怎么写\n![x](images/bad.jpg)\n正文"
    md, title = normalize_compact_note(raw, "map", [])
    assert title == "map 笔记"
    assert "## 怎么写" in md
    assert "images/bad.jpg" not in md


class RepairTeacher:
    def __init__(self):
        self.calls = 0

    def generate_compact(self, **kwargs):
        self.calls += 1
        md = INVALID if self.calls == 1 else VALID
        return SectionDraft(id="overview", index=0, title="Map 课堂笔记", start=0, end=60, markdown=md)


def test_supervisor_repairs_at_most_once_and_keeps_pass():
    teacher = RepairTeacher()
    supervisor = NoteSupervisor(SimpleNamespace(compact_note_max_repairs=1), teacher)
    draft, report = supervisor.generate(
        video_title="map",
        duration=60,
        sections=[],
        approved_frames=[],
        learner=DEFAULT_PROFILE,
    )
    assert teacher.calls == 2
    assert report["repairs"] == 1
    assert report["verdict"] == "pass"
    assert draft.markdown.startswith("# Map 课堂笔记")


def test_compact_note_rejects_fabricated_error_claim():
    note = VALID.replace(
        "nil map 直接写入会 panic，必须先用 make 或字面量初始化。",
        "编译器会报 `cannot use m (type map[string]int) as type string`。",
    )
    report = validate_compact_note(
        note,
        [],
        DEFAULT_PROFILE,
        transcript="字幕只讲了怎么建 map，没有出现这个编译错误。",
    )
    assert report["verdict"] == "revise"
    assert any("找不到证据" in item for item in report["issues"])
    assert report["checks"]["error_claims_grounded"] is False


def test_ensure_compact_images_inserts_approved_frame():
    frames = [{"markdown_path": "images/a.jpg", "caption_hint": "map 代码截图", "content_type": "code", "ocr_confidence": 0.9}]
    out = ensure_compact_images(VALID, frames)
    assert "![map 代码截图](images/a.jpg)" in out
    assert "## 1. 建一个 map" in out


class RecordingTeacher:
    def __init__(self):
        self.calls: list[dict] = []

    def generate_compact(self, **kwargs):
        self.calls.append(kwargs)
        md = INVALID if len(self.calls) == 1 else VALID
        return SectionDraft(id="overview", index=0, title="Map 课堂笔记", start=0, end=60, markdown=md)


def test_repair_round_keeps_the_learner_style_context():
    """The one regeneration that exists to fix problems used to drop the rules."""
    teacher = RecordingTeacher()
    supervisor = NoteSupervisor(SimpleNamespace(compact_note_max_repairs=1), teacher)
    style = "【长期规则】先给能跑的例子，再解释为什么。"
    supervisor.generate(
        video_title="map",
        duration=60,
        sections=[],
        approved_frames=[],
        learner=DEFAULT_PROFILE,
        style_context=style,
    )
    assert len(teacher.calls) == 2
    assert teacher.calls[0]["style_context"] == style
    assert teacher.calls[1]["style_context"] == style, "修订轮丢失了学习档案规则"
    assert teacher.calls[1]["previous_note"], "修订轮必须带上被驳回的稿子"
