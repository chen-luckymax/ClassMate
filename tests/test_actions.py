"""Meeting 待办 → actions.json: only real checkboxes, missing fields stay 待确认."""

import json

from classmate.actions import (
    PENDING,
    collect_actions_from_drafts,
    dedupe_actions,
    extract_actions,
    extract_checkboxes,
    render_actions_section,
    write_actions,
)

NOTE = """# 支付网关迁移评审会

一句话：这次会定下先灰度。

## 1. 灰度范围

讨论了什么：先切 10%，观察一天。

结论：先切 10%。

## 待办

- [ ] 灰度 10% 切流 — 张伟 — 12/20
- [ ] 监控看板补齐 — 李娜
- [ ] 回滚脚本演练 — 待确认 — 待确认

## 风险与分歧

- 李娜担心回滚没演练过。
"""


def test_extracts_item_owner_due():
    actions = extract_actions(NOTE)
    assert [action["item"] for action in actions] == ["灰度 10% 切流", "监控看板补齐", "回滚脚本演练"]
    assert actions[0] == {"item": "灰度 10% 切流", "owner": "张伟", "due": "12/20"}
    assert actions[1]["due"] == PENDING


def test_no_section_means_no_actions():
    assert extract_actions("# 课堂笔记\n\n## 练习\n\n- [ ] 写一个 server\n") == []


def test_plain_bullets_are_not_tasks():
    assert extract_actions("## 待办\n\n- 灰度切流\n- 看板补齐\n") == []


def test_unspaced_hyphen_stays_inside_the_item():
    actions = extract_actions("## 待办\n\n- [ ] 灰度-监控 — 张伟 — 12/20\n")
    assert actions[0]["item"] == "灰度-监控"
    assert actions[0]["owner"] == "张伟"


def test_write_actions_is_json(tmp_path):
    path = tmp_path / "actions.json"
    write_actions(path, "meeting", [{"item": "切流", "owner": "张伟", "due": "12/20"}])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["scenario"] == "meeting"
    assert data["actions"][0]["item"] == "切流"


def test_extract_checkboxes_works_without_a_dedicated_section():
    # Per-section meeting slices use a bold label, not a ## 待办 heading.
    text = "**这一段认领了什么**\n\n- [ ] 补监控 — 李娜 — 周五\n"
    assert extract_checkboxes(text)[0]["item"] == "补监控"


def test_dedupe_ignores_spacing_and_punctuation_drift():
    actions = [
        {"item": "灰度切流 10%", "owner": "张伟", "due": "12/20"},
        {"item": "灰度切流10%", "owner": "张伟", "due": "12/21"},
    ]
    merged = dedupe_actions(actions)
    assert len(merged) == 1
    # First occurrence wins, including its owner/due.
    assert merged[0]["due"] == "12/20"


def test_collect_from_drafts_and_render_roundtrip():
    from types import SimpleNamespace

    drafts = [
        SimpleNamespace(markdown="- [ ] 切流 — 张伟 — 周五"),
        SimpleNamespace(markdown="这段没有认领。"),
        SimpleNamespace(markdown="- [ ] 切流 — 张伟 — 周五"),
    ]
    actions = collect_actions_from_drafts(drafts)
    assert len(actions) == 1

    rendered = render_actions_section(actions)
    assert rendered.startswith("## 待办")
    assert extract_actions(rendered) == actions
