"""Stable backend boundary for the Streamlit UI and the next frontend.

Before this module, ``ui/app.py`` imported ``Orchestrator`` directly. That is a
fine prototype shortcut and a bad integration surface: a new frontend would have
to understand the scanner, LLM clients, job files and docx export before it could
show a progress bar. Everything the UI needs is now behind these five verbs:

    start_run / start_quick / get_status / get_note / explain_segment /
    get_playhead / set_playhead / cancel

The same object is wrapped by ``classmate.api`` for HTTP. Keeping it as a plain
Python service means the current Streamlit app can call it in-process during the
transition, while a future frontend can call the HTTP wrapper without importing
Streamlit at all.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from . import desktop_runs, runner, segment_help
from .orchestrator import Orchestrator, list_runs as _list_runs
from .scenarios import get_scenario
from .utils import read_json

Progress = Callable[[str, float], None]
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")


class ServiceError(RuntimeError):
    """An error the API can report without leaking a traceback or secrets."""


def _validate_run_id(run_id: str) -> str:
    value = str(run_id or "").strip()
    if not value or value in {".", ".."} or not _RUN_ID_RE.fullmatch(value):
        raise ServiceError("run_id 不合法")
    return value


class TaskService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    # -- runs ----------------------------------------------------------

    def start_run(
        self,
        source: str,
        *,
        subtitle: str | None = None,
        cookies: str | None = None,
        cookies_from_browser: str | None = None,
        run_id: str | None = None,
        background: bool = True,
        quick: dict[str, Any] | None = None,
        scenario: str | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        source = (source or "").strip()
        if not source:
            raise ServiceError("source 不能为空")
        scenario_key = get_scenario(scenario).key if scenario else None
        if background:
            job = runner.start_job(
                self.settings,
                source,
                subtitle=subtitle,
                cookies=cookies,
                cookies_from_browser=cookies_from_browser,
                quick=quick,
                run_id=run_id,
                scenario=scenario_key,
            )
            return {"ok": True, "run_id": job["run_id"], "status": "starting", "job": job}

        # A per-run scenario must not leak into the shared Settings object: two
        # runs can be in flight at once and they may be different document types.
        settings = replace(self.settings, note_scenario=scenario_key) if scenario_key else self.settings
        orch = Orchestrator(settings, progress=progress)
        try:
            if quick:
                from .utils import parse_timestamp

                result = orch.run_quick(
                    source,
                    start=parse_timestamp(str(quick.get("start", "00:00"))),
                    duration=float(quick.get("minutes", 3)) * 60.0,
                    cookies=cookies,
                    cookies_from_browser=cookies_from_browser,
                    run_id=run_id,
                )
            else:
                result = orch.run(
                    source,
                    subtitle_path=subtitle,
                    cookies=cookies,
                    cookies_from_browser=cookies_from_browser,
                    run_id=run_id,
                )
            return {"ok": True, "run_id": result.run_id, "status": "completed", "result": result.to_dict()}
        finally:
            orch.close()

    def start_quick(
        self,
        source: str,
        *,
        start: str = "00:00",
        minutes: int = 3,
        background: bool = True,
        scenario: str | None = None,
        progress: Progress | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        source = (source or "").strip()
        if not source:
            raise ServiceError("source 不能为空")
        scenario_key = get_scenario(scenario).key if scenario else None
        if background:
            job = runner.start_job(
                self.settings,
                source,
                quick={"start": start, "minutes": int(minutes)},
                run_id=run_id,
                scenario=scenario_key,
            )
            return {"ok": True, "run_id": job["run_id"], "status": "starting", "job": job}
        from .utils import parse_timestamp

        settings = replace(self.settings, note_scenario=scenario_key) if scenario_key else self.settings
        orch = Orchestrator(settings, progress=progress)
        try:
            result = orch.run_quick(
                source,
                start=parse_timestamp(start),
                duration=float(minutes) * 60.0,
                run_id=run_id,
            )
            return {"ok": True, "run_id": result.run_id, "status": "completed", "result": result.to_dict()}
        finally:
            orch.close()

    def get_status(self, run_id: str) -> dict[str, Any]:
        run_id = _validate_run_id(run_id)
        return runner.job_status(self.settings, run_id)

    def list_runs(self) -> list[dict[str, Any]]:
        return _list_runs(self.settings)

    def cancel(self, run_id: str) -> dict[str, Any]:
        run_id = _validate_run_id(run_id)
        return {"ok": runner.stop_job(self.settings, run_id), "run_id": run_id}

    # -- note / player -------------------------------------------------

    def work_dir(self, run_id: str) -> Path:
        return Path(self.settings.data_dir) / "videos" / _validate_run_id(run_id)

    def get_note(self, run_id: str) -> dict[str, Any]:
        run_id = _validate_run_id(run_id)
        work = self.work_dir(run_id)
        note_path = work / "note.md"
        if not note_path.exists():
            raise ServiceError("这次运行还没有 note.md")
        timeline = read_json(work / "timeline.json", {}) or {}
        report = read_json(work / "report.json", {}) or {}
        state = read_json(work / "run.json", {}) or {}
        return {
            "ok": True,
            "run_id": run_id,
            "markdown": note_path.read_text(encoding="utf-8"),
            "note_path": str(note_path),
            "docx_path": str(work / "note.docx") if (work / "note.docx").exists() else "",
            "timeline": timeline,
            "report": report,
            "status": state.get("status", ""),
            "warnings": state.get("warnings", []),
        }

    def get_timeline(self, run_id: str) -> dict[str, Any]:
        run_id = _validate_run_id(run_id)
        return read_json(self.work_dir(run_id) / "timeline.json", {}) or {}

    def get_video_path(self, run_id: str) -> Path | None:
        timeline = self.get_timeline(run_id)
        value = str(timeline.get("video_path") or "").strip()
        if not value:
            return None
        path = Path(value)
        return path if path.is_file() else None

    def explain_segment(
        self,
        run_id: str,
        t: float,
        *,
        question: str = "",
        video_title: str = "",
    ) -> dict[str, Any]:
        run_id = _validate_run_id(run_id)
        work = self.work_dir(run_id)
        if not (work / "sections.json").exists():
            raise ServiceError("这次运行没有 sections.json，无法定位到具体段落")
        return segment_help.explain_segment(
            work_dir=work,
            t=float(t),
            settings=self.settings,
            question=question,
            video_title=video_title,
        )

    def get_playhead(self, run_id: str) -> dict[str, Any]:
        run_id = _validate_run_id(run_id)
        return desktop_runs.read_ui_t(self.settings, run_id)

    def set_playhead(self, run_id: str, t: float, *, source: str = "player", playing: bool = False) -> dict[str, Any]:
        run_id = _validate_run_id(run_id)
        work = self.work_dir(run_id)
        if not work.exists():
            raise ServiceError("运行目录不存在")
        timeline = read_json(work / "timeline.json", {}) or {}
        duration = float(timeline.get("duration", 0) or 0)
        value = max(0.0, float(t))
        if duration > 0:
            value = min(value, max(0.0, duration))
        desktop_runs.write_ui_t(self.settings, run_id, value, source=source, playing=playing)
        return {"ok": True, "run_id": run_id, **desktop_runs.read_ui_t(self.settings, run_id)}

    # -- exercise practice ----------------------------------------------

    def submit_exercise(
        self,
        payload: dict[str, Any],
        *,
        progress: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Grade one practice submission.

        The grader owns execution/judgement and the archive/profile side effects;
        this method only manages the short-lived collaborators and maps invalid
        input to a client error. No run directory is required: practice can happen
        on an ad-hoc exercise, and ``run_id`` is an optional association label.

        ``progress`` receives coarse grading stages (``running`` / ``grading`` /
        ``formatting``) so the UI can show real stages instead of a fixed wait
        message; it is optional and its failures are swallowed by the grader.
        """
        from .archive import Archive
        from .practice import PracticeGrader
        from .profile import ProfileStore

        code = str(payload.get("code") or "")
        if not code.strip():
            raise ServiceError("提交的作答为空")

        archive = Archive(self.settings)
        profile = ProfileStore(self.settings)
        llm = None
        try:
            teacher = None
            if self.settings.llm_configured and bool(payload.get("use_llm", True)):
                from .llm import get_shared_client
                from .teacher import Teacher

                # The pooled text client is shared across submissions; the
                # Teacher wraps it but does not own the connection.
                llm = get_shared_client(self.settings)
                teacher = Teacher(self.settings, llm, None)

            raw_section = payload.get("section_id")
            section_id = raw_section if isinstance(raw_section, int) else None
            reference = payload.get("reference") if isinstance(payload.get("reference"), dict) else {}
            expected_output = str(payload.get("expected_output") or reference.get("expected_output") or "") or None
            reference_answer = str(payload.get("reference_answer") or reference.get("reference_answer") or "")
            grader = PracticeGrader(archive=archive, profile=profile, teacher=teacher)
            result = grader.submit(
                code=code,
                question=str(payload.get("question") or ""),
                language=str(payload.get("language") or "go"),
                run_id=str(payload.get("run_id") or ""),
                section_id=section_id,
                use_llm=bool(payload.get("use_llm", True)),
                progress=progress,
                expected_output=expected_output,
                reference_answer=reference_answer,
            )
            return {"ok": True, **result}
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        finally:
            archive.close()
            profile.close()
            # The LLM client stays in the shared pool; closing it here would
            # throw away the reused TLS connection on every submission.

    def exercise_history(self, exercise_key: str, limit: int = 10) -> list[dict[str, Any]]:
        """Recent submissions for one extracted exercise (newest first)."""
        from .archive import Archive

        exercise_key = (exercise_key or "").strip()
        if not exercise_key:
            return []
        with Archive(self.settings) as archive:
            return archive.submissions_for_exercise(exercise_key, limit=limit)

    def close(self) -> None:
        """Release the shared pooled LLM clients. Called on service shutdown."""
        from .llm import close_shared_clients

        close_shared_clients()

    # -- health --------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "data_dir": str(self.settings.data_dir),
            "llm_configured": self.settings.llm_configured,
            "background_runs": bool(self.settings.background_runs),
            "version": "0.4.2",
        }
