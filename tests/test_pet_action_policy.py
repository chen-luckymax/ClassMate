"""Pure tests for the D2 action-confirm / cancel / refusal policy."""

from __future__ import annotations

from classmate import pet_action_policy as policy


def test_guard_blocks_without_flow():
    allowed, status = policy.focus_action_guard(None, {"run_id": "r1"}, busy=False)
    assert not allowed
    assert status == policy.NO_FLOW_STATUS


def test_guard_blocks_when_flow_run_mismatches():
    flow = {"run_id": "r1"}
    run = {"run_id": "r2"}
    allowed, status = policy.focus_action_guard(flow, run, busy=False)
    assert not allowed
    assert status == policy.NO_FLOW_STATUS


def test_guard_blocks_when_busy():
    flow = {"run_id": "r1"}
    run = {"run_id": "r1"}
    allowed, status = policy.focus_action_guard(flow, run, busy=True)
    assert not allowed
    assert status == policy.BUSY_STATUS


def test_guard_allows_when_flow_matches_and_idle():
    flow = {"run_id": "r1"}
    run = {"run_id": "r1"}
    allowed, status = policy.focus_action_guard(flow, run, busy=False)
    assert allowed
    assert status == ""


def test_focus_minutes_band():
    assert policy.focus_minutes_in_range(1)
    assert policy.focus_minutes_in_range(180)
    assert not policy.focus_minutes_in_range(0)
    assert not policy.focus_minutes_in_range(-5)
    assert not policy.focus_minutes_in_range(181)
    assert not policy.focus_minutes_in_range(300)
    assert not policy.focus_minutes_in_range("abc")
    assert not policy.focus_minutes_in_range(None)


def test_reply_unknown_action_refused_plainly():
    decision = policy.resolve_action_reply(None)
    assert not decision.pending
    assert "还没接上" in decision.reply


def test_reply_duration_refused_asks_instead():
    action = {"kind": "start_focus", "minutes": None, "duration_refused": True, "confirm": "要开 25 分钟吗？"}
    decision = policy.resolve_action_reply(action)
    assert not decision.pending
    assert decision.reply == "要开 25 分钟吗？"


def test_reply_executable_action_queues_confirm():
    action = {"kind": "open_site", "confirm": "要我打开网页吗？"}
    decision = policy.resolve_action_reply(action)
    assert decision.pending
    assert decision.reply == "要我打开网页吗？"
    assert decision.kind == "open_site"


def test_confirm_ingest_note_with_and_without_url():
    assert policy.confirm_ingest_note({"url": "https://x"}) == "好的，开始整理这个视频…"
    assert policy.confirm_ingest_note({"url": ""}) == "这个视频链接没记全，先不整理了。"


def test_cancel_decision_without_action():
    decision = policy.cancel_action_decision(None)
    assert not decision.had
    assert decision.note == "好，那先不执行。"
    assert not decision.set_cooldown


def test_cancel_ingest_sets_cooldown_and_dismiss_url():
    action = {"kind": "ingest_video", "url": "https://x"}
    decision = policy.cancel_action_decision(action)
    assert decision.had
    assert "不再提示" in decision.note
    assert decision.dismiss_url == "https://x"
    assert decision.set_cooldown


def test_cancel_other_action_plain_note():
    decision = policy.cancel_action_decision({"kind": "dnd_on"})
    assert decision.had
    assert decision.note == "好，那先不执行。"
    assert not decision.set_cooldown


def test_dispatch_notes_per_kind():
    focus_action = {"minutes": 25}
    assert policy.dispatch_action_note("start_focus", focus_action, focus_active=False) == "好的，已开始专注。"
    assert policy.dispatch_action_note("stop_focus", {}, focus_active=True) == "好的，已结束专注。"
    assert policy.dispatch_action_note("stop_focus", {}, focus_active=False) == "好的，现在没在专注。"
    assert policy.dispatch_action_note("open_site", {}, focus_active=False) == "好的，正在打开网页。"
    assert policy.dispatch_action_note("dnd_on", {}, focus_active=False) == "好的，已开启勿扰。"
    assert policy.dispatch_action_note("dnd_off", {}, focus_active=False) == "好的，已关闭勿扰。"
    assert policy.dispatch_action_note("unknown", {}, focus_active=False) == policy.UNKNOWN_ACTION_REPLY


def test_dispatch_start_focus_refuses_out_of_range():
    bad = {"minutes": 200, "duration_refused": True}
    note = policy.dispatch_action_note("start_focus", bad, focus_active=False)
    assert "1–180" in note
