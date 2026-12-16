"""Short optional UI cues for the desktop pet (original synthesized WAVs)."""

from __future__ import annotations

import sys
from pathlib import Path

SOUND_DIR = Path(__file__).resolve().parent.parent / "assets" / "pet" / "sounds"

SOUND_FILES: dict[str, str] = {
    "tap": "tap.wav",
    "chime": "chime.wav",
    "nom": "nom.wav",
    "lullaby": "lullaby.wav",
    "notice": "notice.wav",
}

ACTION_CUES: dict[str, str] = {
    "bounce": "tap",
    "happy": "chime",
    "eat": "nom",
    "icecream": "nom",
    "sleep": "lullaby",
}


def cue_for_action(action_key: str) -> str:
    return ACTION_CUES.get(action_key, "")


def sound_path(cue: str) -> Path | None:
    filename = SOUND_FILES.get(cue)
    return SOUND_DIR / filename if filename else None


def play_sound(cue: str, *, enabled: bool = True) -> bool:
    """Play a non-blocking short cue. Returns False when muted/unavailable."""
    if not enabled:
        return False
    path = sound_path(cue)
    if path is None or not path.is_file():
        return False
    if sys.platform != "win32":
        return False
    try:
        import winsound

        winsound.PlaySound(
            str(path),
            winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        return True
    except Exception:
        return False