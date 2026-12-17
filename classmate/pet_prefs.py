"""Shared desktop-pet preferences (read by both Qt pet and Streamlit pages)."""

from __future__ import annotations

import errno
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import Settings
from .utils import atomic_write_json, read_json


def pet_ui_path(settings: Settings) -> Path:
    return settings.data_dir / "pet_ui.json"


def load_pet_ui(settings: Settings) -> dict[str, Any]:
    data = read_json(pet_ui_path(settings), {})
    return data if isinstance(data, dict) else {}


@contextmanager
def _pet_ui_lock(settings: Settings) -> Iterator[None]:
    """Serialize read-modify-write between the desktop process and Streamlit pages."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    lock_path = settings.data_dir / "pet_ui.lock"
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + 2.0
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("pet_ui.json 正被占用，稍后再试")
                    time.sleep(0.02)
        else:
            import fcntl

            deadline = time.monotonic() + 2.0
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EACCES):
                        raise
                    if time.monotonic() >= deadline:
                        raise TimeoutError("pet_ui.json 正被占用，稍后再试")
                    time.sleep(0.02)
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _write_pet_ui(settings: Settings, payload: dict[str, Any]) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(pet_ui_path(settings), payload)


def save_pet_ui(settings: Settings, payload: dict[str, Any]) -> None:
    with _pet_ui_lock(settings):
        _write_pet_ui(settings, payload)


def update_pet_ui(settings: Settings, **changes: Any) -> dict[str, Any]:
    with _pet_ui_lock(settings):
        data = load_pet_ui(settings)
        data.update(changes)
        _write_pet_ui(settings, data)
        return data


def dnd_enabled(settings: Settings) -> bool:
    value = load_pet_ui(settings).get("dnd", False)
    return value if isinstance(value, bool) else False


def web_voice_enabled(settings: Settings) -> bool:
    """Web mic recording/transcription is paused while desktop DND is on."""
    return not dnd_enabled(settings)