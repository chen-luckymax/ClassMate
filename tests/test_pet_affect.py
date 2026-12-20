"""Pure tests for the A3 companion-affect signal layer."""

from __future__ import annotations

from classmate import pet_affect as affect

BLAME_WORDS = ("笨", "错", "罚", "怪", "批评", "指责")


def test_default_affect_is_calm_with_empty_note():
    state = affect.default_affect()
    assert state.affect == "calm"
    assert state.note == ""


def test_focus_done_and_just_right_are_cheer():
    assert affect.update("calm", affect.FACT_FOCUS_DONE).affect == "cheer"
    assert affect.update("calm", affect.FACT_FEEDBACK_JUST_RIGHT).affect == "cheer"
    assert affect.update("calm", affect.FACT_ANSWERED).affect == "cheer"


def test_not_understood_and_abandoned_are_gentle_concern():
    assert affect.update("calm", affect.FACT_FEEDBACK_NOT_UNDERSTOOD).affect == "concern"
    assert affect.update("calm", affect.FACT_FOCUS_ABANDONED).affect == "concern"


def test_errors_and_refusals_stay_calm_no_punishment():
    assert affect.update("cheer", affect.FACT_ANSWERED_ERROR).affect == "calm"
    assert affect.update("cheer", affect.FACT_REFUSED).affect == "calm"
    assert affect.update("cheer", affect.FACT_CHAT).affect == "calm"


def test_unknown_fact_keeps_current_affect():
    state = affect.update("concern", "something_unexpected")
    assert state.affect == "concern"


def test_notes_are_gentle_and_non_blaming():
    for signal in affect.AFFECTS:
        note = affect.note_for(signal)
        for word in BLAME_WORDS:
            assert word not in note, (signal, word)
    concern = affect.note_for("concern")
    assert concern


def test_refused_after_cheer_does_not_punish():
    state = affect.update("cheer", affect.FACT_REFUSED)
    assert state.affect == "calm"
    for word in BLAME_WORDS:
        assert word not in state.note
