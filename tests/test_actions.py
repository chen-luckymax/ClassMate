"""Meeting 待办 → actions.json: only real checkboxes, missing fields stay 待确认."""

import json

from classmate.actions import PENDING, extract_actions, write_actions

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
