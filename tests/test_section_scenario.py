"""The sectioned fallback must follow the chosen scenario, not the course one.

Long meetings land on this path because ``compact_note_max_seconds`` caps the
whole-document mode. Before the scenario owned a per-section skeleton, they were
written in lecture shape and then graded against lecture headings.
"""

from classmate.config import Settings
from classmate.models import SectionSpec, SubtitleCue
from classmate.orchestrator import Orchestrator
from classmate.profile import ProfileStore

MEETING_SECTION_MD = """## 迁移范围        [00:00]

**这段在说什么**
张伟在讲旧网关在高峰期超时率上升，提议先迁回调。

**定下了什么**
先迁支付回调，对账留到第二阶段。

**谁负责 / 什么时候**
张伟负责回调迁移，下月 15 日前完成。

**这一段认领了什么**
- [ ] 支付回调迁移 — 张伟 — 12/15

**分歧或风险**
李娜担心双写期间对账口径不一致，需要对账组同步确认。
"""


class FakeLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.seen_systems: list[str] = []

    def available(self) -> bool:
        return True

    def chat(self, messages, **kwargs):
        self.seen_systems.append(messages[0]["content"])
        return self.reply


def test_sectioned_fallback_uses_meeting_skeleton(tmp_path):
    llm = FakeLLM(MEETING_SECTION_MD)
    settings = Settings(data_dir=tmp_path / "data", note_scenario="meeting", render_figures=False)
    orchestrator = Orchestrator(settings, llm=llm, profile=ProfileStore(settings))
    spec = SectionSpec(
        id="s1",
        index=1,
        start=0.0,
        end=600.0,
        title_hint="迁移范围",
        cues=[SubtitleCue(0.0, 600.0, "张伟说先迁回调，李娜担心对账口径。")],
    )

    drafts, reports = orchestrator._generate_sections([spec], [], {"known_languages": ["Go"]}, tmp_path / "work")

    assert drafts[0].markdown.startswith("## 迁移范围")
    assert "这段在说什么" in llm.seen_systems[0]
    assert "先跑起来" not in llm.seen_systems[0]
    assert "和 暂未记录 的区别" not in llm.seen_systems[0]
    assert reports[0]["checks"]["structure_complete"] is True
    assert reports[0]["verdict"] == "pass", reports[0]
