"""Print exactly what the archive adds to a generation, before and after a complaint.

Run it after changing anything in archive.py or the teacher prompts:

    .\\.venv\\Scripts\\python.exe scripts\\demo_style_loop.py

It writes to a throwaway database, so it never touches the real archive. The output
is the honest answer to "does it actually remember me?" — if a sentence you typed
is not in the second block, it is not in the prompt either.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classmate.archive import Archive, render_teaching_context
from classmate.config import Settings

COMPLAINT = "别先讲概念，先给一段能跑的例子，再回头解释为什么。"
SECOND = "代码块保留注释，我要能直接抄进项目里。"


def show(title: str, block: str) -> None:
    print(f"\n--- {title} ---")
    print(block if block.strip() else "（空。prompt 与没有档案时一字不差）")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(data_dir=Path(tmp))
        with Archive(settings, path=Path(tmp) / "demo.db") as arc:
            ctx = arc.context_for_section()
            show("第 1 节课之前", render_teaching_context(ctx, placeholder=False))

            arc.add_feedback(run_id="r1", section_key="s02", comment=COMPLAINT, dimension="layout")
            ctx = arc.context_for_section()
            show("写下第一条抱怨之后（临时意见，已进 prompt）", render_teaching_context(ctx, placeholder=False))

            fid = arc.recent_feedback(limit=1)[0]["id"]
            arc.add_rule(COMPLAINT, dimension="layout", scope="global", strength=0.7, evidence_ids=[fid], status="active")
            arc.add_feedback(run_id="r2", section_key="s05", comment=SECOND, dimension="depth")
            ctx = arc.context_for_section(concepts=("goroutine 调度",))
            show("确认成长期规则、又提了一条之后", render_teaching_context(ctx, placeholder=False))

            arc.set_rule_status(arc.all_rules("active")[0]["id"], "retired")
            ctx = arc.context_for_section()
            show("把规则撤掉之后（只余最近意见，不再长期生效）", render_teaching_context(ctx, placeholder=False))


if __name__ == "__main__":
    main()
