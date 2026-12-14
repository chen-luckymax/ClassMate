"""What goes into report.json, separated from the order `_finalize` writes in.

`_finalize` has a fixed IO order (note -> run code -> render figures -> docx ->
timeline -> report) and that order is business logic, so it stays where it is.
The *verdicts* are policy: is this a pass, is the grounding complete, which note
mode was used. They are cheap to test on their own, and they change for reasons
that have nothing to do with file writes.
"""

from __future__ import annotations

from typing import Any

QUALITY_SCOPE = "结构、代码可编译、图片、显式报错原文；概念性结论仍需人工复核"
GROUNDING_SCOPE = "只核对显式编译器/panic 报错；普通行为结论不做逐句事实判定"

# The three things automation cannot answer. Kept as data so the report can
# never quietly drop them.
MANUAL_METRICS_PENDING: dict[str, str] = {
    "image_usefulness": "需要第一质检员对 approved_frames.json 中每张 keep 帧人工判“有用/没用”。",
    "false_kill_rate": "需要从 dropped 帧随机抽 10 张人工复核。",
    "user_test": "第 4 周找 3 个用户测试后再填写。",
}


def quality_status(critic_summary: dict[str, Any], curation_metrics: dict[str, Any]) -> str:
    """A pass needs every section to pass *and* no frame left unreviewed."""
    passed = critic_summary.get("pass_rate") == 1.0
    unreviewed = curation_metrics.get("unreviewed", 0)
    return "pass" if passed and unreviewed == 0 else "needs_review"


def grounding_summary(critic_reports: list[dict[str, Any]], cue_count: int) -> dict[str, Any]:
    """Summarise explicit-error grounding without claiming more than it checks.

    Compact notes report ``error_claims_grounded``; per-section notes report
    ``errors_are_real``. A report with neither counts as grounded, which matches
    the old behaviour: absence of a claim means nothing was asserted.
    """
    values = []
    for report in critic_reports:
        if not isinstance(report, dict):
            continue
        checks = report.get("checks") or {}
        values.append(checks.get("error_claims_grounded", checks.get("errors_are_real")))
    return {
        "transcript_cues": cue_count,
        "explicit_error_claims_grounded": all(value is not False for value in values),
        "scope": GROUNDING_SCOPE,
    }


def note_mode(drafts: list[Any]) -> str:
    """One overview draft means the compact path ran; several means per-section."""
    if len(drafts) == 1 and getattr(drafts[0], "id", "") == "overview":
        return "compact"
    return "sections"


def manual_metrics_pending() -> dict[str, str]:
    """A copy, so a caller mutating the report cannot change the defaults."""
    return dict(MANUAL_METRICS_PENDING)
