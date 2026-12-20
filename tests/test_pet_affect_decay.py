"""Clock-injected expiry tests for the companion-affect signal layer."""

from __future__ import annotations

from classmate import pet_affect as affect

BLAME_WORDS = ("笨", "错", "罚", "怪", "批评", "指责")

CHEER_TTL = affect.TTL_SECONDS["cheer"]
CONCERN_TTL = affect.TTL_SECONDS["concern"]


def _state(signal: str, since: float) -> affect.AffectState:
    return affect.AffectState(signal, affect.note_for(signal), since=since)


def test_ttl_budget_matches_spec():
    assert 180 <= CHEER_TTL <= 300
    assert CONCERN_TTL == 600
    assert affect.TTL_SECONDS["focus"] is None
    assert affect.TTL_SECONDS["calm"] is None


def test_concern_expires_after_ttl():
    state = _state("concern", 0.0)
    assert affect.decay(state, now=CONCERN_TTL - 1).affect == "concern"
    decayed = affect.decay(state, now=CONCERN_TTL)
    assert decayed.affect == "calm"
    assert decayed.note == ""


def test_cheer_expires_after_ttl():
    state = _state("cheer", 0.0)
    assert affect.decay(state, now=CHEER_TTL - 1).affect == "cheer"
    decayed = affect.decay(state, now=CHEER_TTL)
    assert decayed.affect == "calm"
    assert decayed.note == ""


def test_focus_does_not_expire_on_timer():
    state = _state("focus", 0.0)
    assert affect.decay(state, now=10_000_000).affect == "focus"
    assert affect.decay(state, now=10_000_000).note == affect.note_for("focus")


def test_calm_never_decays():
    state = _state("calm", 0.0)
    assert affect.decay(state, now=10_000_000).affect == "calm"


def test_update_stamps_since_and_decays_expired_cheer():
    stamped = affect.update("calm", affect.FACT_FOCUS_DONE, now=100.0)
    assert stamped.affect == "cheer"
    assert stamped.since == 100.0
    later = affect.decay(stamped, now=100.0 + CHEER_TTL)
    assert later.affect == "calm"
    assert later.note == ""


def test_focus_done_then_cheer_expires():
    focused = affect.update("calm", affect.FACT_FOCUS_STARTED, now=0.0)
    assert focused.affect == "focus"
    cheer = affect.update(focused.affect, affect.FACT_FOCUS_DONE, now=10.0)
    assert cheer.affect == "cheer"
    # Long after the burst: the cheer has faded back to calm.
    assert affect.decay(cheer, now=300.0).affect == "calm"


def test_unknown_fact_keeps_current_after_decay():
    kept = affect.update(_state("concern", 0.0), "something_unexpected", now=0.0)
    assert kept.affect == "concern"
    expired = affect.decay(kept, now=10_000_000)
    assert expired.affect == "calm"
    assert expired.note == ""


def test_refused_and_error_have_no_blame_words():
    for fact in (affect.FACT_REFUSED, affect.FACT_ANSWERED_ERROR):
        state = affect.update("cheer", fact, now=0.0)
        assert state.affect == "calm"
        for word in BLAME_WORDS:
            assert word not in state.note, (fact, word)


def test_unstamped_state_is_never_expired():
    state = affect.AffectState("concern", affect.note_for("concern"), since=None)
    assert affect.decay(state, now=10_000_000).affect == "concern"


def test_current_alias_matches_decay():
    state = _state("cheer", 0.0)
    assert affect.current(state, now=CHEER_TTL) == affect.decay(state, now=CHEER_TTL)
    assert affect.current(state, now=CHEER_TTL).affect == "calm"
