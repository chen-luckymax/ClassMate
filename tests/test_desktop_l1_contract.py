"""P6-B desktop path: answer_question (used by the pet card) obeys L1 contract."""

from __future__ import annotations

import json
from pathlib import Path

from classmate import tutor
from classmate.config import Settings
from classmate.core import Database
from classmate.tutor.focus_flow import LEVEL_LIMITS, count_sentences
from classmate.tutor import service as tutor_service


def _seed_run(settings: Settings) -> Path:
    run_dir = settings.data_dir / "videos" / "run_l1"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "timeline.json").write_text(
        json.dumps({"title": "Go 基础", "duration": 20.0}, ensure_ascii=False),
        encoding="utf-8",
    )
    (run_dir / "run.json").write_text(json.dumps({"status": "completed"}), encoding="utf-8")
    (run_dir / "note.md").write_text("# 笔记\nmaxSum 保存最大连续子数组和。\n", encoding="utf-8")
    (run_dir / "subtitle.json").write_text(
        json.dumps(
            {"cues": [{"start": 0.0, "end": 4.0, "text": "maxSum 保存最大连续子数组和"}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return run_dir


def test_desktop_answer_question_l1_retries_and_trims(tmp_path: Path, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.data_dir / "classmate.db")
    assert db.initialize() == Database.supported_version()
    run_dir = _seed_run(settings)

    calls: list[str] = []
    long_answer = "。".join(
        f"要点{i}：这里展开很多内容用来超过一句话字数上限" for i in range(6)
    )

    def fake_builder(_settings):
        def generator(prompt: str) -> str:
            calls.append(prompt)
            return long_answer

        return generator

    monkeypatch.setattr(tutor_service, "build_llm_generator", fake_builder)

    meta: dict = {}
    answer = tutor.answer_question(
        settings,
        work_dir=run_dir,
        timeline={"title": "Go 基础", "duration": 20.0},
        playhead=0.0,
        question="请用一句话直答",
        focus_text="maxSum // 最大连续子数组和",
        level="L1",
        meta_out=meta,
    )
    assert len(calls) == 2, "overlong L1 desktop answer must retry once"
    assert len(answer) <= LEVEL_LIMITS["L1"]
    assert count_sentences(answer) <= 2
    assert meta.get("level") == "L1"