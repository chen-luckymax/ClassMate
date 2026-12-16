"""Shared desktop-pet preferences (read by both Qt pet and Streamlit pages)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import Settings
from .utils import atomic_write_json, read_json


def pet_ui_path(settings: Settings) -> Path:
    return settings.data_dir / "pet_ui.json"


def load_pet_ui(settings: Settings) -> dict[str, Any]:
    data = read_json(pet_ui_path(settings), {})
    return data if isinstance(data, dict) else {}


def save_pet_ui(settings: Settings, payload: dict[str, Any]) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(pet_ui_path(settings), payload)


def update_pet_ui(settings: Settings, **changes: Any) -> dict[str, Any]:
    data = load_pet_ui(settings)
    data.update(changes)
    save_pet_ui(settings, data)
    return data


def dnd_enabled(settings: Settings) -> bool:
    value = load_pet_ui(settings).get("dnd", False)
    return value if isinstance(value, bool) else False