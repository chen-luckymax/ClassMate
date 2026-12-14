"""Verdict policy for report.json, tested without building a run.

`_finalize` owns the write order and the file hashes. These functions own what
the verdicts mean, so a change to "what counts as a pass" is a one-line diff in
a testable place instead of a diff buried in a 100-line method.
"""

from __future__ import annotations

from classmate.models import SectionDraft
from classmate.reporting import (
    MANUAL_METRICS_PENDING,
    grounding_summary,
    manual_metrics_pending,
    note_mode,
    quality_status,
)


def test_pass_needs_all_sections_and_no_unreviewed_frames():
    assert quality_status({"pass_rate": 1.0}, {"unreviewed": 0}) == "pass"
    assert quality_status({"pass_rate": 1.0}, {"unreviewed": 2}) == "needs_review"
    assert quality_status({"pass_rate": 0.75}, {"unreviewed": 0}) == "needs_review"
    assert quality_status({}, {}) == "needs_review"


def test_grounding_reads_both_check_names():
    compact = [{"checks": {"error_claims_grounded": True}}]
    sectioned = [{"checks": {"errors_are_real": True}}]
    assert grounding_summary(compact, 12)["explicit_error_claims_grounded"] is True
    assert grounding_summary(sectioned, 12)["explicit_error_claims_grounded"] is True
    assert grounding_summary([{"checks": {"errors_are_real": False}}], 3)[
        "explicit_error_claims_grounded"
    ] is False


def test_grounding_ignores_non_dict_reports_and_missing_checks():
    assert grounding_summary([], 0)["explicit_error_claims_grounded"] is True
    assert grounding_summary([{"checks": {}}], 1)["explicit_error_claims_grounded"] is True
    assert grounding_summary(["not a report"], 1)["explicit_error_claims_grounded"] is True


def test_grounding_keeps_the_cue_count():
    summary = grounding_summary([], 42)
    assert summary["transcript_cues"] == 42
    assert summary["scope"]


def test_note_mode_distinguishes_overview_from_sections():
    overview = SectionDraft(id="overview", index=0, title="整课", start=0.0, end=60.0, markdown="x")
    one = SectionDraft(id="s1", index=1, title="一节", start=0.0, end=60.0, markdown="x")
    two = SectionDraft(id="s2", index=2, title="二节", start=60.0, end=120.0, markdown="x")
    assert note_mode([overview]) == "compact"
    assert note_mode([one, two]) == "sections"
    assert note_mode([]) == "sections"


def test_manual_metrics_are_returned_as_a_copy():
    first = manual_metrics_pending()
    first["image_usefulness"] = "改坏了"
    assert manual_metrics_pending()["image_usefulness"] == MANUAL_METRICS_PENDING["image_usefulness"]
    assert set(manual_metrics_pending()) == {"image_usefulness", "false_kill_rate", "user_test"}
