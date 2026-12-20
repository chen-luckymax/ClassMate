"""Tests for the exercise grading loop (practice.PracticeGrader).

No real Go toolchain or LLM is used: execution and judgement are injected. The
one real ProfileStore case points profile_url at "" so it cannot POST at a
running local profile service; file de-duplication is the behaviour under test.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from classmate.archive import Archive
from classmate.config import Settings
from classmate.practice import (
    PracticeGrader,
    exercise_key_for,
    normalize_error_signature,
    parse_judgement,
)
from classmate.profile import ProfileStore

QUESTION = "下面的程序输出不符合预期，请只改一处修复它。"
CODE = "package main\nfunc main() {\n\tx := 1\n\t_ = x\n}\n"


class FakeProfile:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def add_pitfall(self, error: str, cause: str = "") -> dict:
        self.calls.append((error, cause))
        return {}


class FakeTeacher:
    def __init__(self, raw: str | None = None, exc: Exception | None = None) -> None:
        self.raw = raw
        self.exc = exc
        self.calls = 0

    def grade_exercise(self, **_kwargs) -> str:
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.raw or ""


def make_run(status: str = "ok", stdout: str = "", stderr: str = "", reason: str = ""):
    def _run(_code: str, timeout: float | None = None):
        return SimpleNamespace(
            status=status,
            returncode=0 if status == "ok" else 1,
            stdout=stdout,
            stderr=stderr,
            reason=reason,
        )

    return _run


@pytest.fixture
def archive(tmp_path):
    arc = Archive(Settings(data_dir=tmp_path), path=tmp_path / "classmate.db")
    yield arc
    arc.close()


def test_compile_error_is_judged_incorrect_and_synced_as_clean_pitfall(archive):
    stderr = "# command-line-arguments\n./main.go:9:2: declared and not used: x\n"
    grader = PracticeGrader(
        archive=archive,
        profile=FakeProfile(),
        executor=make_run("error", stderr=stderr),
    )

    result = grader.submit(code=CODE, question=QUESTION)

    assert result["verdict"] == "incorrect"
    assert result["correct"] is False
    assert result["pitfall_recorded"] is True
    error, cause = grader.profile.calls[0]
    assert "main.go" not in error
    assert "9:2" not in error
    assert "declared and not used: x" in error

    key = exercise_key_for(QUESTION)
    assert result["exercise_key"] == key
    rows = archive.submissions_for_exercise(key)
    assert len(rows) == 1
    row = rows[0]
    assert row["verdict"] == "incorrect"
    assert row["exec_status"] == "error"
    assert row["pitfall_synced"] == 1
    assert row["code"] == CODE.strip()
    assert result["submission_id"] == row["id"]


def test_successful_run_without_llm_is_uncertain_not_pass(archive):
    grader = PracticeGrader(archive=archive, profile=FakeProfile(), executor=make_run("ok", stdout="1\n"))

    result = grader.submit(code=CODE, question=QUESTION)

    assert result["exec_status"] == "ok"
    assert result["verdict"] == "uncertain"
    assert result["correct"] is None
    assert result["pitfall_recorded"] is False
    assert grader.profile.calls == []
    row = archive.recent_submissions()[0]
    assert row["passed"] == 0
    assert "模型" in result["feedback"]


def test_deterministic_expected_output_match_skips_teacher(archive):
    teacher = FakeTeacher('{"verdict":"correct"}')
    profile = FakeProfile()
    grader = PracticeGrader(
        archive=archive,
        profile=profile,
        teacher=teacher,
        executor=make_run("ok", stdout="42\n"),
    )

    result = grader.submit(code=CODE, question=QUESTION, expected_output="42")

    assert result["verdict"] == "correct"
    assert result["correct"] is True
    assert teacher.calls == 0


def test_deterministic_expected_output_mismatch_asks_teacher_for_explanation_but_stays_incorrect(archive):
    teacher = FakeTeacher(
        '{"verdict":"correct","feedback":"实际打印了 99，题目要 42，把 main 里的打印值改回 42。","error_kind":"logic_error","cause":"常量写错"}'
    )
    profile = FakeProfile()
    grader = PracticeGrader(
        archive=archive,
        profile=profile,
        teacher=teacher,
        executor=make_run("ok", stdout="99\n"),
    )

    result = grader.submit(code=CODE, question=QUESTION, expected_output="42")

    assert result["verdict"] == "incorrect"
    assert result["correct"] is False
    assert teacher.calls == 1
    assert result["error_kind"] == "wrong_output"
    assert "把 main 里的打印值改回 42" in result["feedback"]


def test_deterministic_expected_output_mismatch_without_teacher_still_explains_diff(archive):
    profile = FakeProfile()
    grader = PracticeGrader(
        archive=archive,
        profile=profile,
        teacher=None,
        executor=make_run("ok", stdout="99\n"),
    )

    result = grader.submit(code=CODE, question=QUESTION, expected_output="42")

    assert result["verdict"] == "incorrect"
    assert result["correct"] is False
    assert "99" in result["feedback"] and "42" in result["feedback"]


def test_llm_correct_verdict_marks_passed_without_pitfall(archive):
    teacher = FakeTeacher('{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}')
    profile = FakeProfile()
    grader = PracticeGrader(
        archive=archive, profile=profile, teacher=teacher, executor=make_run("ok", stdout="2\n")
    )

    result = grader.submit(code=CODE, question=QUESTION)

    assert result["verdict"] == "correct"
    assert result["correct"] is True
    assert result["feedback"] == "改对了。"
    assert profile.calls == []
    assert archive.recent_submissions()[0]["passed"] == 1


def test_logic_error_uses_stable_kind_but_long_feedback_does_not_become_pitfall(archive):
    profile = FakeProfile()
    teacher = FakeTeacher(
        '{"verdict":"incorrect","feedback":"循环边界写错，应从 0 开始。","error_kind":"wrong_output","cause":"差一错误"}'
    )
    grader = PracticeGrader(
        archive=archive, profile=profile, teacher=teacher, executor=make_run("ok", stdout="99\n")
    )
    result = grader.submit(code=CODE, question=QUESTION)

    assert result["verdict"] == "incorrect"
    assert profile.calls == [("wrong_output", "差一错误")]

    # A model that only writes a prose explanation with no stable label must not
    # create a de-dup-resistant pitfall entry.
    profile2 = FakeProfile()
    teacher2 = FakeTeacher(
        '{"verdict":"incorrect","feedback":"你的循环边界写错了，应该从下标零开始而不是一。","error_kind":"","cause":""}'
    )
    grader2 = PracticeGrader(
        archive=archive, profile=profile2, teacher=teacher2, executor=make_run("ok")
    )
    grader2.submit(code=CODE, question="另一道题")
    assert profile2.calls == []


def test_sandbox_block_is_not_learner_pitfall_and_skips_llm(archive):
    teacher = FakeTeacher('{"verdict":"correct"}')
    profile = FakeProfile()
    grader = PracticeGrader(
        archive=archive,
        profile=profile,
        teacher=teacher,
        executor=make_run("blocked", reason="包含未允许的 import：os"),
    )

    result = grader.submit(code='package main\nimport "os"\nfunc main(){}\n', question=QUESTION)

    assert result["verdict"] == "blocked"
    assert result["correct"] is None
    assert result["pitfall_recorded"] is False
    assert profile.calls == []
    assert teacher.calls == 0
    assert "os" in result["feedback"]


def test_timeout_is_recorded_as_pitfall(archive):
    profile = FakeProfile()
    grader = PracticeGrader(
        archive=archive,
        profile=profile,
        executor=make_run("timeout", stderr="运行超过 30 秒，可能有死循环"),
    )
    result = grader.submit(code=CODE, question=QUESTION)
    assert result["verdict"] == "incorrect"
    assert result["exec_status"] == "timeout"
    assert result["pitfall_recorded"] is True
    assert profile.calls and "死循环" in profile.calls[0][0]


def test_teacher_failure_degrades_to_execution_signal(archive):
    grader = PracticeGrader(
        archive=archive,
        profile=FakeProfile(),
        teacher=FakeTeacher(exc=RuntimeError("boom")),
        executor=make_run("ok", stdout="1\n"),
    )
    result = grader.submit(code=CODE, question=QUESTION)
    assert result["verdict"] == "uncertain"
    assert any(w.startswith("judge_failed") for w in result["warnings"])


def test_executor_exception_does_not_raise(archive):
    def broken(_code):
        raise RuntimeError("runner down")

    grader = PracticeGrader(archive=archive, executor=broken)
    result = grader.submit(code=CODE, question=QUESTION)
    assert result["exec_status"] == "error"
    assert any(w.startswith("executor_failed") for w in result["warnings"])


def test_same_error_with_different_line_and_temp_path_dedupes_in_profile(tmp_path):
    settings = Settings(data_dir=tmp_path, profile_url="")
    store = ProfileStore(settings, path=tmp_path / "learner.json")
    try:
        current = {
            "stderr": "# cmd\n./main.go:9:2: declared and not used: x\n",
        }

        def executor(_code: str):
            return SimpleNamespace(
                status="error", returncode=1, stdout="", stderr=current["stderr"], reason=""
            )

        grader = PracticeGrader(profile=store, executor=executor)
        grader.submit(code=CODE, question=QUESTION)
        current["stderr"] = (
            "# cmd\nC:\\Users\\me\\AppData\\Local\\Temp\\classmate_go_run_abc\\main.go:12:5: "
            "declared and not used: x\n"
        )
        grader.submit(code=CODE, question=QUESTION)

        pitfalls = store.get()["pitfalls_hit"]
        errors = [p["error"] for p in pitfalls]
        assert len(errors) == 1
        assert errors[0] == "declared and not used: x"
    finally:
        store.close()


def test_exercise_key_is_stable_and_empty_without_question():
    assert exercise_key_for("a b\nc") == exercise_key_for("abc")
    assert exercise_key_for("") == ""
    assert exercise_key_for("   ") == ""
    assert exercise_key_for("题一") != exercise_key_for("题二")


def test_normalize_error_signature_strips_location_and_hex():
    sig = normalize_error_signature(
        "/tmp/classmate_go_run_x/main.go:18:9: cannot use 0xAF as string\n"
    )
    assert "main.go" not in sig
    assert "18:9" not in sig
    assert "0xAF" not in sig
    assert "cannot use" in sig


def test_parse_judgement_accepts_fences_and_surrounding_text():
    assert parse_judgement('{"verdict":"correct","feedback":"ok"}')["verdict"] == "correct"
    fenced = parse_judgement('```json\n{"verdict":"incorrect","feedback":"x"}\n```')
    assert fenced["verdict"] == "incorrect"
    embedded = parse_judgement('结果：{"verdict":"weird","feedback":"x"} 完')
    assert embedded["verdict"] == "uncertain"
    assert parse_judgement("not json at all") is None
    assert parse_judgement("") is None
    assert parse_judgement(None) is None


@pytest.mark.parametrize(
    "status,stderr,expected_fragment",
    [
        ("error", "./main.go:2:1: declared and not used: x", "代码没有成功运行"),
        ("timeout", "运行超过 30 秒", "运行超时"),
        ("missing_go", "", "未找到 Go 工具链"),
    ],
)
def test_deterministic_statuses_skip_llm(archive, status, stderr, expected_fragment):
    teacher = FakeTeacher('{"verdict":"correct"}')
    grader = PracticeGrader(
        archive=archive,
        profile=FakeProfile(),
        teacher=teacher,
        executor=make_run(status, stderr=stderr),
    )

    result = grader.submit(code=CODE, question=QUESTION)

    assert teacher.calls == 0
    assert expected_fragment in result["feedback"]
    # A deterministic run must not invent a pass verdict.
    assert result["verdict"] in {"incorrect", "uncertain"}


def test_unsupported_language_skips_llm(archive):
    teacher = FakeTeacher('{"verdict":"correct"}')
    grader = PracticeGrader(archive=archive, profile=FakeProfile(), teacher=teacher)

    result = grader.submit(code=CODE, question=QUESTION, language="python")

    assert teacher.calls == 0
    assert result["exec_status"] == "unsupported"
    assert "人工判断" in result["feedback"]


def test_progress_stages_for_llm_path(archive):
    stages: list[str] = []
    teacher = FakeTeacher('{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}')
    grader = PracticeGrader(
        archive=archive,
        profile=FakeProfile(),
        teacher=teacher,
        executor=make_run("ok", stdout="1\n"),
    )

    result = grader.submit(code=CODE, question=QUESTION, progress=stages.append)

    assert stages == ["running", "grading"]
    assert result["verdict"] == "correct"


def test_progress_stages_for_deterministic_path(archive):
    stages: list[str] = []
    grader = PracticeGrader(
        archive=archive,
        profile=FakeProfile(),
        executor=make_run("error", stderr="./main.go:2:1: declared and not used: x\n"),
    )

    result = grader.submit(code=CODE, question=QUESTION, progress=stages.append)

    assert stages == ["running", "formatting"]
    assert result["verdict"] == "incorrect"


def test_progress_callback_exception_does_not_fail_grading(archive):
    def bad(_stage: str) -> None:
        raise RuntimeError("ui boom")

    teacher = FakeTeacher('{"verdict":"correct","feedback":"改对了。"}')
    grader = PracticeGrader(
        archive=archive,
        profile=FakeProfile(),
        teacher=teacher,
        executor=make_run("ok", stdout="1\n"),
    )

    result = grader.submit(code=CODE, question=QUESTION, progress=bad)

    assert result["verdict"] == "correct"


def test_service_submit_exercise_judges_once_with_capped_tokens(tmp_path, monkeypatch):
    from classmate import llm as llm_module
    from classmate.service import TaskService

    settings = Settings(data_dir=tmp_path, llm_base_url="http://127.0.0.1:9", llm_api_key="k")
    instances: list[FakeClient] = []
    close_calls: list[int] = [0]

    class FakeClient:
        def __init__(self, _settings: Settings) -> None:
            self.chat_calls = 0
            self.kwargs: dict[str, Any] = {}
            instances.append(self)

        def available(self) -> bool:
            return True

        def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> str:
            self.chat_calls += 1
            self.kwargs = kwargs
            return '{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}'

        def close(self) -> None:
            close_calls[0] += 1

    monkeypatch.setattr(llm_module, "OpenAICompatibleClient", FakeClient)

    service = TaskService(settings)
    stages: list[str] = []
    result = service.submit_exercise(
        {"code": CODE, "question": QUESTION, "language": "go", "run_id": "r1"},
        progress=stages.append,
    )

    assert result["verdict"] == "correct"
    assert len(instances) == 1
    assert instances[0].chat_calls == 1
    kwargs = instances[0].kwargs
    assert kwargs["max_tokens"] <= 260
    assert kwargs["timeout"] <= 30
    assert kwargs["retries"] == 0
    assert stages == ["running", "grading"]
    # Stage breakdown is recorded for slow-path diagnosis.
    assert set(result["timings"]) >= {"run", "judge", "formatting", "total"}
    # The pooled client must stay open after one submission.
    assert close_calls[0] == 0


def test_service_reuses_pooled_client_and_judge_cache_across_submissions(tmp_path, monkeypatch):
    from classmate import llm as llm_module
    from classmate.service import TaskService

    settings = Settings(data_dir=tmp_path, llm_base_url="http://127.0.0.1:9", llm_api_key="k")
    instances: list[FakeClient] = []
    close_calls: list[int] = [0]

    class FakeClient:
        def __init__(self, _settings: Settings) -> None:
            self.chat_calls = 0
            instances.append(self)

        def available(self) -> bool:
            return True

        def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> str:
            self.chat_calls += 1
            return '{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}'

        def close(self) -> None:
            close_calls[0] += 1

    monkeypatch.setattr(llm_module, "OpenAICompatibleClient", FakeClient)

    service = TaskService(settings)
    first = service.submit_exercise(
        {"code": CODE, "question": QUESTION, "language": "go", "run_id": "r1"},
    )
    second = service.submit_exercise(
        {"code": CODE, "question": QUESTION, "language": "go", "run_id": "r1"},
    )

    # One pooled client reused; the second submission hits the shared judge cache.
    assert len(instances) == 1
    assert instances[0].chat_calls == 1
    assert close_calls[0] == 0
    assert "judge_cache_hit" in second["warnings"]
    assert first["verdict"] == "correct"
    assert second["verdict"] == "correct"


def test_shared_client_rebuilds_when_settings_change(tmp_path, monkeypatch):
    from classmate import llm as llm_module
    from classmate.llm import get_shared_client

    instances: list[object] = []

    class FakeClient:
        def __init__(self, settings: Settings) -> None:
            instances.append(self)

        def close(self) -> None:
            pass

    monkeypatch.setattr(llm_module, "OpenAICompatibleClient", FakeClient)

    s1 = Settings(data_dir=tmp_path, llm_base_url="http://127.0.0.1:9", llm_api_key="k")
    s2 = Settings(data_dir=tmp_path, llm_base_url="http://127.0.0.1:8", llm_api_key="k")
    c1 = get_shared_client(s1)
    c2 = get_shared_client(s1)
    c3 = get_shared_client(s2)

    assert c1 is c2
    assert c2 is not c3
    assert len(instances) == 2


# -- shared judge cache behaviour --------------------------------------------


def test_repeat_submission_across_graders_hits_shared_cache():
    teacher = FakeTeacher('{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}')
    g1 = PracticeGrader(profile=FakeProfile(), teacher=teacher, executor=make_run("ok", stdout="1\n"))
    g2 = PracticeGrader(profile=FakeProfile(), teacher=teacher, executor=make_run("ok", stdout="1\n"))

    first = g1.submit(code=CODE, question=QUESTION)
    second = g2.submit(code=CODE, question=QUESTION)

    assert teacher.calls == 1
    assert "judge_cache_hit" in second["warnings"]
    assert first["verdict"] == second["verdict"] == "correct"


def test_judge_cache_expires_after_ttl(monkeypatch):
    from classmate import judge_cache as judge_cache_module

    monkeypatch.setattr(judge_cache_module, "_JUDGE_CACHE_TTL_S", 0.05)
    teacher = FakeTeacher('{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}')
    grader = PracticeGrader(teacher=teacher, executor=make_run("ok", stdout="1\n"))

    grader.submit(code=CODE, question=QUESTION)
    time.sleep(0.08)
    grader.submit(code=CODE, question=QUESTION)
    assert teacher.calls == 2


def test_judge_cache_bounded_size():
    from classmate import judge_cache as judge_cache_module

    for i in range(judge_cache_module._JUDGE_CACHE_MAX + 5):
        judge_cache_module.store_judge(f"k{i}", {"verdict": "correct"})
    assert judge_cache_module.judge_cache_size() <= judge_cache_module._JUDGE_CACHE_MAX


def test_judge_cache_concurrent_submissions_are_safe():
    teacher = FakeTeacher('{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}')
    grader = PracticeGrader(teacher=teacher, executor=make_run("ok", stdout="1\n"))
    barrier = threading.Barrier(8)
    results: list[dict[str, Any]] = []

    def _worker() -> None:
        barrier.wait()
        results.append(grader.submit(code=CODE, question=QUESTION))

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Single-flight: one owner calls the judge, the other seven wait on the
    # in-flight event and read the stored verdict once it is released.
    assert teacher.calls == 1
    assert len(results) == 8
    assert all(r["verdict"] == "correct" for r in results)


def test_failed_judge_is_not_cached_as_a_verdict():
    class _FlakyTeacher:
        def __init__(self) -> None:
            self.calls = 0

        def grade_exercise(self, **_kwargs: Any) -> str:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary timeout")
            return '{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}'

    teacher = _FlakyTeacher()
    grader = PracticeGrader(teacher=teacher, executor=make_run("ok", stdout="1\n"))

    first = grader.submit(code=CODE, question=QUESTION)
    second = grader.submit(code=CODE, question=QUESTION)

    assert first["verdict"] == "uncertain"
    assert any(w.startswith("judge_failed") for w in first["warnings"])
    # A transient failure must not poison the cache for the next 10 minutes.
    assert second["verdict"] == "correct"
    assert teacher.calls == 2


def test_judge_cache_does_not_cross_configurations():
    class _FakeSettings:
        def __init__(self, model: str) -> None:
            self.text_model = model
            self.llm_base_url = "http://127.0.0.1:9"
            self.vision_base_url = "http://127.0.0.1:9"

    class _FakeTeacher:
        def __init__(self, settings: _FakeSettings) -> None:
            self.settings = settings
            self.calls = 0

        def grade_exercise(self, **_kwargs: Any) -> str:
            self.calls += 1
            return '{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}'

    t1 = _FakeTeacher(_FakeSettings("model-a"))
    t2 = _FakeTeacher(_FakeSettings("model-b"))
    g1 = PracticeGrader(teacher=t1, executor=make_run("ok", stdout="1\n"))
    g2 = PracticeGrader(teacher=t2, executor=make_run("ok", stdout="1\n"))

    g1.submit(code=CODE, question=QUESTION)
    g2.submit(code=CODE, question=QUESTION)

    assert t1.calls == 1
    assert t2.calls == 1


def test_empty_code_is_rejected():
    grader = PracticeGrader()
    with pytest.raises(ValueError):
        grader.submit(code="   ", question=QUESTION)


def test_legacy_submissions_table_is_migrated(tmp_path):
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE submissions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          section_id INTEGER,
          language TEXT NOT NULL DEFAULT '',
          code TEXT NOT NULL DEFAULT '',
          passed INTEGER NOT NULL DEFAULT 0,
          stderr TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        );
        INSERT INTO submissions (language, code, passed, stderr, created_at)
        VALUES ('go', 'old code', 0, 'old error', '2026-01-01T00:00:00');
        """
    )
    conn.commit()
    conn.close()

    arc = Archive(Settings(data_dir=tmp_path), path=db)
    try:
        assert arc.available()
        old = arc.recent_submissions()
        assert len(old) == 1
        assert old[0]["code"] == "old code"
        assert old[0]["verdict"] == ""
        assert old[0]["pitfall_synced"] == 0

        sid = arc.add_submission(
            language="go",
            code="new code",
            passed=True,
            verdict="correct",
            exec_status="ok",
            exercise_key="k1",
            feedback="good",
        )
        assert sid > old[0]["id"]
        rows = arc.submissions_for_exercise("k1")
        assert len(rows) == 1
        assert rows[0]["passed"] == 1
        assert rows[0]["feedback"] == "good"
    finally:
        arc.close()
