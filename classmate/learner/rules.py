"""Pure learning-update rules for learner evidence (no IO)."""

from __future__ import annotations

import math
from dataclasses import dataclass

SIGNAL_RULES: dict[str, dict[str, float | bool | str]] = {
    "correct": {"obs": 1.0, "weight": 1.0, "misconception": False, "negative": False, "label": "答对"},
    "wrong": {"obs": 0.0, "weight": 1.0, "misconception": True, "negative": True, "label": "答错"},
    "just_right": {"obs": 0.8, "weight": 0.6, "misconception": False, "negative": False, "label": "节奏正好"},
    "too_fast": {"obs": 0.35, "weight": 0.5, "misconception": False, "negative": True, "label": "讲得太快"},
    "not_understood": {"obs": 0.1, "weight": 0.8, "misconception": True, "negative": True, "label": "没听懂"},
    "self_check_pass": {"obs": 0.8, "weight": 0.7, "misconception": False, "negative": False, "label": "检查题通过"},
    "self_check_fail": {"obs": 0.15, "weight": 0.8, "misconception": True, "negative": True, "label": "检查题未通过"},
}


@dataclass(frozen=True)
class SignalOutcome:
    mastery: float
    confidence: float
    seen_count: int
    status: str
    weight: float
    creates_misconception: bool
    label: str


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def apply_signal(mastery: float, confidence: float, seen_count: int, signal: str) -> SignalOutcome:
    """Update mastery/confidence from one explainable observation.

    ``confidence`` acts as the amount of prior evidence; each signal moves the
    mastery estimate toward its observation and raises confidence slightly.
    """
    rule = SIGNAL_RULES.get(signal)
    if rule is None:
        raise ValueError(f"未知学习信号：{signal}")
    if not math.isfinite(float(mastery)) or not math.isfinite(float(confidence)):
        raise ValueError("掌握度/置信度必须是有限数字")
    if isinstance(seen_count, bool):
        raise ValueError("seen_count 必须是整数")
    try:
        seen_clean = int(seen_count)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("seen_count 必须是整数") from exc
    prior = max(0.0, float(confidence)) * 4.0
    observation = float(rule["obs"])
    weight = float(rule["weight"])
    updated_mastery = _clamp((_clamp(mastery) * prior + observation) / (prior + 1.0))
    updated_confidence = _clamp(float(confidence) + 0.15 * weight)
    if bool(rule["negative"]):
        status = "confused" if updated_mastery < 0.8 else "learning"
    else:
        status = "learned" if updated_mastery >= 0.8 else "learning"
    return SignalOutcome(
        mastery=round(updated_mastery, 4),
        confidence=round(updated_confidence, 4),
        seen_count=max(0, seen_clean) + 1,
        status=status,
        weight=weight,
        creates_misconception=bool(rule["misconception"]),
        label=str(rule["label"]),
    )