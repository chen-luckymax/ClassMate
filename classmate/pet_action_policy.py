"""Pure action-confirm / cancel / refusal policy for the desktop pet.

D2 deliverable: the decisions previously inline in ``pet_focus_mixin`` —
focus-action guards, pending-action replies, confirm / cancel notes and
per-kind dispatch notes — are collected here as plain data and pure
functions. The mixin keeps all host calls, signal emission and chat
appending; this module never touches Qt, the controller or tutor.

Strings are preserved verbatim so existing behaviour assertions
(``test_pet_focus_flow`` / ``test_focus_duration``) keep passing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MIN_FOCUS_MINUTES = 1
MAX_FOCUS_MINUTES = 180

# -- focus action guards ------------------------------------------------------

NO_FLOW_STATUS = "现在没有在讲的一段。"
BUSY_STATUS = "小页还在讲上一段…"

UNKNOWN_ACTION_REPLY = "这个动作小页还没接上。"
UNSUPPORTED_ACTION_REPLY = (
    "这个动作小页还没接上，我不会假装执行；记笔记可以点右上角「打开网页」去写。"
)
DEFAULT_FOCUS_REFUSED_REPLY = "目前专注支持 1–180 分钟，要我先开 25 分钟吗？"


@dataclass(frozen=True)
class ActionReply:
    """Result of resolving a described action to a pending confirm or reply."""

    pending: bool
    reply: str
    kind: str


@dataclass(frozen=True)
class CancelDecision:
    """Result of cancelling a pending action."""

    had: bool
    note: str
    dismiss_url: str
    set_cooldown: bool


def focus_action_guard(flow: dict[str, Any] | None, run: dict[str, Any] | None, busy: bool) -> tuple[bool, str]:
    """Preconditions for driving the L1–L4 focus ladder.

    Returns ``(allowed, status)``; ``status`` is non-empty only when blocked.
    """
    flow_run = str(flow.get("run_id") or "") if isinstance(flow, dict) else ""
    run_id = str(run.get("run_id") or "") if isinstance(run, dict) else ""
    if not flow or flow_run != run_id:
        return False, NO_FLOW_STATUS
    if busy:
        return False, BUSY_STATUS
    return True, ""


def focus_minutes_in_range(minutes: Any) -> bool:
    """Whether a requested focus duration sits inside the 1–180 minute band."""
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        return False
    return MIN_FOCUS_MINUTES <= value <= MAX_FOCUS_MINUTES


def resolve_action_reply(action: dict[str, Any] | None) -> ActionReply:
    """Map a described action to a pending confirm or an honest refusal.

    Mirrors the mixin's ``_handle_action`` branch: unknown actions are
    refused plainly, out-of-range durations ask instead of starting a
    default session, and executable actions queue a confirm.
    """
    if action is None:
        return ActionReply(False, UNSUPPORTED_ACTION_REPLY, "")
    kind = str(action.get("kind") or "")
    if action.get("duration_refused"):
        reply = str(action.get("confirm") or DEFAULT_FOCUS_REFUSED_REPLY)
        return ActionReply(False, reply, kind)
    reply = str(action.get("confirm") or "")
    return ActionReply(True, reply, kind)


def confirm_ingest_note(action: dict[str, Any]) -> str:
    """Confirm note for an ingest-video pending action."""
    url = str(action.get("url") or "")
    if url:
        return "好的，开始整理这个视频…"
    return "这个视频链接没记全，先不整理了。"


def cancel_action_decision(action: dict[str, Any] | None) -> CancelDecision:
    """Cancel decision: note, optional dismissed URL and cooldown request."""
    if not action:
        return CancelDecision(False, "好，那先不执行。", "", False)
    kind = str(action.get("kind") or "")
    url = str(action.get("url") or "")
    if kind == "ingest_video" and url:
        return CancelDecision(True, "好，这次先不整理；这个页面不再提示。", url, True)
    return CancelDecision(True, "好，那先不执行。", "", False)


def dispatch_action_note(kind: str, action: dict[str, Any], focus_active: bool) -> str:
    """Post-dispatch note for a confirmed pending action.

    ``focus_active`` reports whether a focus session was already running;
    the stop_focus branch keeps the existing honest "not focused" wording.
    """
    if kind == "start_focus":
        minutes = action.get("minutes")
        if action.get("duration_refused") or not focus_minutes_in_range(minutes):
            return DEFAULT_FOCUS_REFUSED_REPLY
        return "好的，已开始专注。"
    if kind == "stop_focus":
        if focus_active:
            return "好的，已结束专注。"
        return "好的，现在没在专注。"
    if kind == "open_site":
        return "好的，正在打开网页。"
    if kind == "dnd_on":
        return "好的，已开启勿扰。"
    if kind == "dnd_off":
        return "好的，已关闭勿扰。"
    return UNKNOWN_ACTION_REPLY
