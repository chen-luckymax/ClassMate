"""Exercise submission grading and mistake feedback.

This is the backend half of the practice loop. It deliberately separates three
concerns so the storage layer does not grow a second, divergent "pitfall" table:

- **What the learner submitted** (code, real output, verdict, model feedback) is
  an append-only event in :class:`~classmate.archive.Archive` (``submissions``).
- **The learner's current weak points** that later generation must see live in
  :class:`~classmate.profile.ProfileStore` (``pitfalls_hit``), the same profile
  :class:`Orchestrator` injects into prompts. The archive ``pitfalls`` table is not
  written here; reconciling the two stores is a separate storage-boundary task.
- **Whether the answer is correct** is distinct from "it compiled and ran".
  Without a model that checks the statement against the output, a runnable
  submission is reported as ``uncertain`` rather than a pass.

The module depends on small duck-typed collaborators (executor / teacher /
archive / profile) so every branch is testable without Go, an LLM, or a network.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable

from .code_runner import run_go_snippet
from .exercises import exercise_key_for
from . import judge_cache
from .judge_cache import clear_judge_cache

__all__ = ["PracticeGrader", "GradeResult", "exercise_key_for", "normalize_error_signature", "parse_judgement", "clear_judge_cache"]

# A compiler/location prefix such as ``./main.go:9:2:`` or
# ``C:\tmp\classmate_go_run_x\main.go:12:5``. The leading path is consumed as
# well so a fresh temp directory per run does not defeat de-duplication.
_GO_LOCATION = re.compile(r"(?:\S*[\\/])?[\w.-]+\.go:\d+(?::\d+)?:?\s*")
_HEX_ADDRESS = re.compile(r"0x[0-9a-fA-F]+")
_WHITESPACE = re.compile(r"\s+")
_SENTENCE_PUNCT = re.compile(r"[。！？!?；;]")

_VERDICTS = {"correct", "incorrect", "uncertain", "blocked"}

# The judge verdict cache itself lives in :mod:`classmate.judge_cache`; the TTL,
# size cap and locking are module-level there so submissions across graders share it.


@dataclass(frozen=True)
class GradeResult:
    exercise_key: str
    language: str
    exec_status: str
    verdict: str
    correct: bool | None
    stdout: str
    stderr: str
    feedback: str
    error_kind: str
    cause: str
    pitfall_recorded: bool
    submission_id: int
    warnings: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "exercise_key": self.exercise_key,
            "language": self.language,
            "exec_status": self.exec_status,
            "verdict": self.verdict,
            # null means "could not be judged", distinct from a wrong answer.
            "correct": self.correct,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "feedback": self.feedback,
            "error_kind": self.error_kind,
            "cause": self.cause,
            "pitfall_recorded": self.pitfall_recorded,
            "submission_id": self.submission_id,
            "warnings": list(self.warnings),
            # Stage breakdown for slow-path diagnosis: run / judge / formatting.
            "timings": dict(self.timings),
        }


def normalize_error_signature(stderr: str, stdout: str = "") -> str:
    """Strip volatile paths, line numbers and addresses from a Go error.

    The same mistake otherwise looks unique on every run because the temp
    directory and line/column shift. We keep the compiler's message body and cap
    length; the result is what gets de-duplicated into the learner profile.
    """
    text = (stderr or "").strip()
    if not text:
        text = (stdout or "").strip()
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    located = [line for line in lines if ".go:" in line and not line.startswith("\t")]
    if located:
        picked = located[:3]
    else:
        panic = [line for line in lines if line.startswith("panic:")]
        picked = panic[:1] if panic else lines[-2:]
    signature = " | ".join(picked)
    signature = _GO_LOCATION.sub("", signature)
    signature = _HEX_ADDRESS.sub("0x…", signature)
    signature = _WHITESPACE.sub(" ", signature).strip(" |")
    return signature[:200]


def parse_judgement(raw: str | None) -> dict[str, str] | None:
    """Parse the grader model's JSON contract.

    Returns ``None`` when the model produced no usable object; the caller then
    falls back to deterministic execution signals instead of trusting prose.
    """
    if not raw:
        return None
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    data: Any = None
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                data = json.loads(match.group(0))
            except json.JSONDecodeError:
                data = None
    if not isinstance(data, dict):
        return None

    verdict = str(data.get("verdict", "")).strip().lower()
    if verdict not in {"correct", "incorrect", "uncertain"}:
        verdict = "uncertain"

    def clean(key: str, limit: int) -> str:
        return str(data.get(key, "") or "").strip()[:limit]

    return {
        "verdict": verdict,
        "feedback": clean("feedback", 120),
        "error_kind": clean("error_kind", 20),
        "cause": clean("cause", 60),
    }


class PracticeGrader:
    """Grade one submission and route the durable side effects.

    All collaborators are optional: with no archive/profile/teacher the grader
    still returns an execution-based result, and every persistence failure is
    downgraded to a warning rather than losing the learner's answer.
    """

    def __init__(
        self,
        *,
        archive: Any = None,
        profile: Any = None,
        teacher: Any = None,
        executor: Callable[[str], Any] | None = None,
        judge_scope: str | None = None,
    ) -> None:
        self.archive = archive
        self.profile = profile
        self.teacher = teacher
        self.executor = executor or run_go_snippet
        # The judge cache is shared process-wide; the scope keeps verdicts from
        # one model/teacher being reused under a different configuration.
        self._judge_scope = judge_scope or judge_cache.judge_scope_fingerprint(teacher)

    def submit(
        self,
        *,
        code: str,
        question: str = "",
        language: str = "go",
        run_id: str = "",
        section_id: int | None = None,
        use_llm: bool = True,
        progress: Callable[[str], None] | None = None,
        expected_output: str | None = None,
        reference_answer: str = "",
    ) -> dict[str, Any]:
        code = (code or "").strip()
        if not code:
            raise ValueError("提交的作答为空")
        language = (language or "go").strip().lower() or "go"
        exercise_key = exercise_key_for(question)
        warnings: list[str] = []
        timings: dict[str, float] = {}

        t0 = time.monotonic()
        self._notify(progress, "running")

        stdout, stderr, reason = "", "", ""
        if language == "go":
            run = self._execute(code, warnings)
            exec_status = str(getattr(run, "status", "error"))
            stdout = str(getattr(run, "stdout", "") or "")
            stderr = str(getattr(run, "stderr", "") or "")
            reason = str(getattr(run, "reason", "") or "")
            if exec_status == "blocked" and reason and not stderr:
                stderr = reason
        elif language == "text":
            # Text/application exercises are never executed locally; the
            # answer is graded by the model against the question and key.
            exec_status = "text"
        else:
            exec_status = "unsupported"
        timings["run"] = round(time.monotonic() - t0, 3)

        fallback = self._fallback(exec_status, stderr, reason)
        verdict, feedback, error_kind, cause = fallback

        # Deterministic basis: an exact expected-output match skips the model
        # (fast and objective). A mismatch is still an objective "incorrect",
        # but when a teacher is available we ask it for a targeted explanation
        # (what differs and which line to fix) instead of returning a generic
        # "输出不一致" sentence.
        deterministic: tuple[str, str, str, str] | None = None
        mismatch = False
        if exec_status == "ok" and expected_output is not None:
            if self._normalize_stdout(stdout) == self._normalize_stdout(expected_output):
                shown_out = self._brief_output(stdout)
                deterministic = ("correct", f"运行输出和预期一致：{shown_out}。", "", "")
            else:
                mismatch = True
                deterministic = (
                    "incorrect",
                    self._mismatch_feedback(stdout, expected_output),
                    "wrong_output",
                    "",
                )
        # A deterministic "uncertain" can still be upgraded by the model; an
        # objective mismatch keeps verdict=incorrect but may use its feedback.

        t1 = time.monotonic()
        can_judge_by_model = exec_status == "ok" or (language == "text" and exec_status == "text")
        will_judge = (deterministic is None or mismatch) and can_judge_by_model and use_llm and self.teacher is not None
        judgement = None
        if deterministic is not None and not mismatch:
            verdict, feedback, error_kind, cause = deterministic
        elif will_judge:
            self._notify(progress, "grading")
            judgement = self._cached_judge(
                question,
                code,
                stdout,
                stderr,
                expected_output,
                warnings,
                language=language,
                reference_answer=reference_answer,
            )
        else:
            if deterministic is not None:
                verdict, feedback, error_kind, cause = deterministic
            self._notify(progress, "formatting")
        timings["judge"] = round(time.monotonic() - t1, 3)
        if judgement is not None:
            if mismatch:
                # Expected-output mismatch is a hard fact: never let the model
                # turn it into a pass, only borrow its explanation.
                verdict = "incorrect"
                feedback = judgement["feedback"] or feedback
                error_kind = "wrong_output"
                cause = judgement["cause"] or cause
            else:
                verdict = judgement["verdict"] or verdict
                feedback = judgement["feedback"] or feedback
                error_kind = judgement["error_kind"] or error_kind
                cause = judgement["cause"] or cause

        # A real compile/run failure is a hard fact no model verdict can upgrade.
        if exec_status in {"error", "timeout"}:
            verdict = "incorrect"

        pitfall_signature = self._pitfall_signature(exec_status, stderr, error_kind)
        pitfall_recorded = False
        if verdict == "incorrect" and pitfall_signature and self.profile is not None:
            try:
                self.profile.add_pitfall(pitfall_signature, cause or feedback[:120])
                pitfall_recorded = True
            except Exception as exc:  # profile outage must not fail grading
                warnings.append(f"pitfall_sync_failed:{type(exc).__name__}")

        t2 = time.monotonic()
        correct = True if verdict == "correct" else False if verdict == "incorrect" else None
        submission_id = self._persist(
            section_id=section_id,
            run_id=run_id,
            exercise_key=exercise_key,
            question=question,
            language=language,
            code=code,
            passed=correct is True,
            exec_status=exec_status,
            verdict=verdict,
            stdout=stdout,
            stderr=stderr,
            feedback=feedback,
            error_kind=error_kind,
            pitfall_synced=pitfall_recorded,
        )
        timings["formatting"] = round(time.monotonic() - t2, 3)
        timings["total"] = round(time.monotonic() - t0, 3)

        return GradeResult(
            exercise_key=exercise_key,
            language=language,
            exec_status=exec_status,
            verdict=verdict if verdict in _VERDICTS else "uncertain",
            correct=correct,
            stdout=stdout[:4000],
            stderr=stderr[:4000],
            feedback=feedback,
            error_kind=error_kind,
            cause=cause,
            pitfall_recorded=pitfall_recorded,
            submission_id=submission_id,
            warnings=warnings,
            timings=timings,
        ).to_dict()

    # -- internals ---------------------------------------------------------

    @staticmethod
    def _normalize_stdout(text: str) -> str:
        """Whitespace-insensitive stdout normalization for deterministic compare."""
        lines = [line.strip() for line in str(text or "").splitlines()]
        return "\n".join(line for line in lines if line)

    @staticmethod
    def _brief_output(text: str, limit: int = 60) -> str:
        one_line = " ".join(str(text or "").split())
        if not one_line:
            return "（无输出）"
        return one_line if len(one_line) <= limit else one_line[:limit] + "…"

    @classmethod
    def _mismatch_feedback(cls, stdout: str, expected_output: str) -> str:
        actual = cls._brief_output(stdout)
        expected = cls._brief_output(expected_output)
        return f"实际输出是「{actual}」，预期是「{expected}」；对照题面检查打印内容、计算逻辑或循环边界。"

    @staticmethod
    def _notify(progress: Callable[[str], None] | None, stage: str) -> None:
        """Report a grading stage; a misbehaving UI callback must not fail grading."""
        if progress is None:
            return
        try:
            progress(stage)
        except Exception:  # UI callback outage stays out of the grading path
            pass

    def _execute(self, code: str, warnings: list[str]) -> Any:
        try:
            return self.executor(code)
        except Exception as exc:  # an executor crash is not the learner's fault
            warnings.append(f"executor_failed:{type(exc).__name__}")
            return SimpleNamespace(
                status="error",
                returncode=None,
                stdout="",
                stderr=f"执行器异常：{type(exc).__name__}: {exc}",
                reason="",
            )

    def _cached_judge(
        self,
        question: str,
        code: str,
        stdout: str,
        stderr: str,
        expected_output: str | None,
        warnings: list[str],
        *,
        language: str = "go",
        reference_answer: str = "",
    ) -> dict[str, str] | None:
        """Judge one submission, reusing the shared cache within the TTL."""
        cache_reference = reference_answer if language == "text" else expected_output
        key = judge_cache.judge_cache_key(
            self._judge_scope, question, code, stdout, stderr, cache_reference
        )
        for _attempt in range(2):
            hit, cached = judge_cache.lookup_judge(key)
            if hit:
                warnings.append("judge_cache_hit")
                return cached
            owner, event = judge_cache.acquire_judge(key)
            if owner:
                judgement: dict[str, str] | None = None
                try:
                    judgement = self._judge(
                        question,
                        code,
                        "text" if language == "text" else "ok",
                        stdout,
                        stderr,
                        warnings,
                        expected_output,
                        language=language,
                        reference_answer=reference_answer,
                    )
                finally:
                    judge_cache.release_judge(key, judgement)
                return judgement
            # An identical submission is already being judged; wait for it
            # instead of sending the same prompt to the model twice.
            event.wait(45.0)
            hit, cached = judge_cache.lookup_judge(key)
            if hit:
                warnings.append("judge_cache_hit")
                return cached
            # The owner failed (its None was not cached): loop once to try to
            # become the owner and judge again rather than duplicating at once.
        return None

    def _judge(
        self,
        question: str,
        code: str,
        exec_status: str,
        stdout: str,
        stderr: str,
        warnings: list[str],
        expected_output: str | None = None,
        *,
        language: str = "go",
        reference_answer: str = "",
    ) -> dict[str, str] | None:
        try:
            raw = self.teacher.grade_exercise(
                question=question,
                code=code,
                exec_status=exec_status,
                stdout=stdout,
                stderr=stderr,
                expected_output=str(expected_output or ""),
                language=language,
                reference_answer=reference_answer,
            )
        except Exception as exc:
            warnings.append(f"judge_failed:{type(exc).__name__}")
            return None
        parsed = parse_judgement(raw)
        if parsed is None:
            warnings.append("judge_unparseable")
        return parsed

    @staticmethod
    def _fallback(exec_status: str, stderr: str, reason: str) -> tuple[str, str, str, str]:
        if exec_status == "blocked":
            detail = reason or stderr or "未通过安全检查"
            return "blocked", f"代码没有进入运行：{detail}", "blocked", ""
        if exec_status == "timeout":
            return "incorrect", "运行超时，可能存在死循环或计算量过大。", "timeout", ""
        if exec_status == "error":
            signature = normalize_error_signature(stderr)
            detail = signature or "请查看错误输出。"
            return "incorrect", f"代码没有成功运行：{detail}", "execution_error", ""
        if exec_status == "missing_go":
            return "uncertain", "本机未找到 Go 工具链，未能真实运行，结论仅供参考。", "missing_toolchain", ""
        if exec_status == "text":
            return "uncertain", "还没有可用的模型批改，先对照参考答案自己检查。", "no_model", ""
        if exec_status == "unsupported":
            return "uncertain", "当前语言暂不支持自动运行，需要结合题面人工判断。", "unsupported_language", ""
        return "uncertain", "代码可以运行，但没有可用的模型判断输出是否符合题意。", "", ""

    @staticmethod
    def _pitfall_signature(exec_status: str, stderr: str, error_kind: str) -> str:
        # Real compiler/runtime output is already stable after normalization.
        if exec_status in {"error", "timeout"}:
            signature = normalize_error_signature(stderr)
            if signature:
                return signature
            if exec_status == "timeout":
                return "运行超时（可能存在死循环）"
        kind = (error_kind or "").strip()
        # For logic errors there is no stderr anchor. Only accept a short label;
        # a whole model sentence would not de-duplicate and would spam the profile.
        if kind and len(kind) <= 40 and "\n" not in kind and not _SENTENCE_PUNCT.search(kind):
            return kind
        return ""

    def _persist(self, **fields: Any) -> int:
        if self.archive is None:
            return 0
        try:
            return int(self.archive.add_submission(**fields) or 0)
        except Exception:
            # Archive methods normally swallow their own errors; this is the guard
            # for a signature mismatch so grading never fails on bookkeeping.
            return 0
