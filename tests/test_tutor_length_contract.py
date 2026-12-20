"""P6-B: per-level answer length contract for the tutor service.

Covers the model path (one strict retry, then sentence-boundary trimming), the
fallback path (model missing / model failure), every level boundary, and the
no-level path keeping the legacy 8000-char ceiling. Evidence counters are read
back from the persisted ``tutor.explanation_created`` event payload.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from classmate.config import Settings
from classmate.core import Database
from classmate.tutor import TutorService
from classmate.tutor.focus_flow import LEVEL_LIMITS, count_sentences


@pytest.fixture()
def env(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    assert db.initialize() == Database.supported_version()
    return settings, db


def _generator(responses: list[str], calls: list[str]):
    def gen(prompt: str) -> str:
        calls.append(prompt)
        return responses[min(len(calls) - 1, len(responses) - 1)]
    return gen


def _event_payload(db: Database, explanation_id: str) -> dict[str, Any]:
    with db.read() as conn:
        row = conn.execute(
            "SELECT payload FROM events WHERE type='tutor.explanation_created' AND aggregate_id=?",
            (explanation_id,),
        ).fetchone()
    return json.loads(row["payload"]) if row else {}


def _long_items(n: int, seed: str = "要点") -> str:
    return "。".join(
        f"{seed}{i}：第{i}条解释，内容拉长用来突破这一级别的字数上限" for i in range(n)
    )


def test_l1_overlong_answer_retried_once_then_trimmed(env):
    _, db = env
    calls: list[str] = []
    long_answer = _long_items(6)
    assert len(long_answer) > LEVEL_LIMITS["L1"]

    service = TutorService(db, generator=_generator([long_answer, long_answer], calls))
    result = service.explain(
        "这段在干嘛？",
        focus_text="maxSum // 最大连续子数组和",
        level="L1",
    )

    assert len(calls) == 2, "over-long L1 answer must be retried once"
    assert "补充硬性长度要求" in calls[1]
    answer = result["answer"]
    assert len(answer) <= LEVEL_LIMITS["L1"]
    assert count_sentences(answer) <= 2
    payload = _event_payload(db, result["id"])
    assert payload["length_trimmed"] is True


def test_retry_still_long_compressed_at_sentence_boundary(env):
    _, db = env
    calls: list[str] = []
    long_answer = _long_items(6)

    service = TutorService(db, generator=_generator([long_answer, long_answer], calls))
    result = service.explain(
        "这段在干嘛？",
        focus_text="func add(l, r int) int { return l + r } // 求和：l 与 r 相加",
        level="L1",
    )

    answer = result["answer"]
    assert len(answer) <= LEVEL_LIMITS["L1"]
    assert count_sentences(answer) <= 2
    # Compression keeps leading whole sentences; later numbered items are gone.
    for i in range(2, 6):
        assert f"要点{i}" not in answer
    payload = _event_payload(db, result["id"])
    assert payload["length_trimmed"] is True


@pytest.mark.parametrize("level", ["L2", "L3", "L4"])
def test_level_upper_boundaries_enforced(env, level: str):
    _, db = env
    calls: list[str] = []
    over = "结论。" + "字" * 800
    assert len(over) > LEVEL_LIMITS[level]

    service = TutorService(db, generator=_generator([over, over], calls))
    result = service.explain(
        "这段在干嘛？",
        focus_text="切片是 Go 的动态数组，底层是数组加长度和容量",
        level=level,
    )

    assert len(result["answer"]) <= LEVEL_LIMITS[level]
    assert len(calls) == 2


def test_no_level_keeps_long_answer_under_legacy_ceiling(env):
    _, db = env
    calls: list[str] = []
    long_answer = "字" * 5000

    service = TutorService(db, generator=_generator([long_answer], calls))
    result = service.explain(
        "这段在干嘛？",
        focus_text="切片是 Go 的动态数组，底层是数组加长度和容量",
    )

    assert result["mode"] == "model"
    assert len(result["answer"]) == 5000
    payload = _event_payload(db, result["id"])
    assert payload["length_trimmed"] is False


@pytest.mark.parametrize("level", ["L1", "L2", "L3", "L4"])
def test_focus_fallback_model_missing_respects_level(env, level: str):
    _, db = env
    service = TutorService(db)
    result = service.explain(
        "这段在干嘛？",
        focus_text="func add(l, r int) int { return l + r } // 求和：l 与 r 相加",
        level=level,
    )
    assert len(result["answer"]) <= LEVEL_LIMITS[level]
    if level == "L1":
        assert count_sentences(result["answer"]) <= 2


@pytest.mark.parametrize("level", ["L1", "L2", "L3", "L4"])
def test_focus_fallback_model_failure_respects_level(env, level: str):
    _, db = env

    def broken(_prompt: str) -> str:
        raise RuntimeError("模型不可用")

    service = TutorService(db, generator=broken)
    result = service.explain(
        "这段在干嘛？",
        focus_text="if i > maxSum { maxSum = i }",
        level=level,
    )
    assert result["degraded"] is True
    assert len(result["answer"]) <= LEVEL_LIMITS[level]
    if level == "L1":
        assert count_sentences(result["answer"]) <= 2


def test_api_route_injected_generator_long_l1_is_constrained(env, monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient

    from classmate.api_fast import app as app_module
    from classmate.api_fast.app import create_app

    settings, db = env
    long_answer = _long_items(6)
    calls: list[str] = []

    def fake_builder(_settings: Any):
        return _generator([long_answer, long_answer], calls)

    monkeypatch.setattr(app_module, "build_llm_generator", fake_builder)
    app = create_app(settings, db, token="p6-contract", auto_import=False)

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/explanations",
            headers={"X-ClassMate-Token": "p6-contract"},
            json={
                "question": "这段在干嘛？",
                "focus_text": "maxSum // 最大连续子数组和",
                "level": "L1",
                "use_model": True,
            },
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(body["answer"]) <= LEVEL_LIMITS["L1"]
    assert count_sentences(body["answer"]) <= 2
    assert len(calls) == 2
