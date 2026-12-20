"""30-case golden evaluation for Tutor v1 (deterministic scaffold + fake model)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from classmate.config import Settings
from classmate.core import Database
from classmate.learner import LearnerRepository
from classmate.tutor import TutorService, index_cues

_DATA = json.loads(Path(__file__).with_name("tutor_golden_v1.json").read_text(encoding="utf-8"))
_CASES = _DATA["cases"]
_TIMECODE_RE = re.compile(r"\[\d{2,}:\d{2}(?::\d{2})?\]")


def _setup_case(db: Database, repo: LearnerRepository, ops: list[dict]) -> None:
    for op in ops or []:
        kind = op["op"]
        if kind == "signal":
            for _ in range(int(op.get("repeat", 1))):
                repo.record_signal(
                    op["concept"], op["signal"],
                    detail=op.get("detail"), misconception_text=op.get("misconception_text", ""),
                )
        elif kind == "edge":
            repo.add_edge(
                op["from"], op["to"],
                relation=op.get("relation", "prerequisite"), weight=float(op.get("weight", 0.5)),
            )
        elif kind == "preference":
            repo.set_preference(op["key"], op["value"])
        elif kind == "practice":
            repo.record_practice_result(
                op["exercise_key"], bool(op["correct"]), concept=op["concept"],
                question=op.get("question", ""), error=op.get("error", ""),
            )
        elif kind == "resolve_all":
            for item in repo.get_me()["misconceptions"]:
                repo.resolve_misconception(item["id"])
        else:  # pragma: no cover - guard against typos in the dataset
            raise AssertionError(f"unknown setup op: {kind}")


def _build_generator(spec: dict | None, captured: list[str]):
    if spec is None:
        return None
    kind = spec.get("kind")

    def generate(prompt: str) -> str:
        captured.append(prompt)
        if kind == "raise":
            raise RuntimeError("fake model unavailable")
        if kind == "no_citation":
            return "这段课讲得挺好，你自己再看看。"
        if kind == "long":
            return "结论：goroutine 是轻量级协程。[00:00]" + "超长回答" * 3000
        if kind == "static":
            return str(spec.get("answer") or "")
        raise AssertionError(f"unknown generator kind: {kind}")

    return generate


def test_golden_dataset_shape():
    assert len(_CASES) == 30
    assert len({c["id"] for c in _CASES}) == 30
    categories = {c["category"] for c in _CASES}
    assert categories == {
        "anchor_correct", "citation_timecode", "prereq_bridge", "preference_example",
        "misconception", "unknown_honesty", "model_degrade", "prompt_injection",
    }
    for case in _CASES:
        assert case["question"].strip() and case["expect"]


@pytest.mark.parametrize("case", _CASES, ids=[c["id"] for c in _CASES])
def test_tutor_golden_case(case: dict, tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    assert db.initialize() == Database.supported_version()
    for media_id, cues in _DATA["runs"].items():
        assert index_cues(db, media_id, cues) == len(cues)
    repo = LearnerRepository(db)
    _setup_case(db, repo, case.get("setup") or [])
    captured: list[str] = []
    generator = _build_generator(case.get("generator"), captured)
    tutor = TutorService(db, settings=settings, generator=generator)
    result = tutor.explain(
        case["question"],
        media_id=case.get("media_id", ""),
        playhead=case.get("playhead"),
        concept=case.get("concept", ""),
        top_k=int(case.get("top_k", 3)),
    )
    exp = case["expect"]
    answer = result["answer"]
    citations = result["citations"]
    if "grounded" in exp:
        assert result["grounded"] is exp["grounded"], (case["id"], result)
    if "degraded" in exp:
        assert result["degraded"] is exp["degraded"], (case["id"], result)
    if "mode" in exp:
        assert result["mode"] == exp["mode"], (case["id"], result)
    if exp.get("citations_nonempty"):
        assert citations, (case["id"], result)
    if exp.get("citations_empty"):
        assert citations == [], (case["id"], result)
    if "citations_include" in exp:
        codes = {c["timecode"] for c in citations}
        assert set(exp["citations_include"]) <= codes, (case["id"], codes, result)
    if "any_citation_text_contains" in exp:
        joined = "\n".join(c["text"] for c in citations)
        assert all(token in joined for token in exp["any_citation_text_contains"]), (case["id"], joined)
    if exp.get("answer_timecode_pattern"):
        assert _TIMECODE_RE.search(answer), (case["id"], answer)
    for token in exp.get("answer_contains", []):
        assert token in answer, (case["id"], token, answer)
    for token in exp.get("answer_not_contains", []):
        assert token not in answer, (case["id"], token, answer)
    if "anchors_min" in exp:
        assert len(result["anchors"]) >= exp["anchors_min"], (case["id"], result["anchors"])
    prompt = "\n".join(captured)
    if exp.get("prompt_absent"):
        assert not captured and not prompt, (case["id"], prompt[:500])
    for token in exp.get("prompt_contains", []):
        assert token in prompt, (case["id"], token, prompt[:500])
    if exp.get("single_evidence_tags"):
        assert captured and prompt.count("<evidence>") == 1, (case["id"], prompt)
        assert prompt.count("</evidence>") == 1, (case["id"], prompt)
    with db.read() as conn:
        saved = conn.execute(
            "SELECT grounded, mode, citations_json FROM explanations WHERE id = ?", (result["id"],)
        ).fetchone()
        event = conn.execute(
            "SELECT COUNT(*) FROM events WHERE type='tutor.explanation_created' AND aggregate_id=?",
            (result["id"],),
        ).fetchone()[0]
    assert saved is not None and bool(saved["grounded"]) is result["grounded"]
    assert saved["mode"] == result["mode"] and json.loads(saved["citations_json"]) == citations
    assert event == 1