from __future__ import annotations

import json
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .archive import Archive, teaching_context
from .critic import Critic, summary_checks
from .closing import (
    collect_labeled_blocks,
    has_section_containing,
    insert_before_heading,
    render_labeled_section,
    strip_section_heading,
    synthesis_material,
)
from .curator import Curator, curation_metrics, save_curation
from .llm import LLMError, OpenAICompatibleClient
from .models import CurationDecision, FrameCandidate, RunResult, SectionDraft, SectionSpec
from .note_supervisor import NoteSupervisor
from .profile import ProfileStore
from .reporting import (
    QUALITY_SCOPE,
    grounding_summary,
    manual_metrics_pending,
    note_mode,
    quality_status,
)
from .run_index import pick_best_runs
from .scanner import (
    extract_frames,
    ffmpeg_cmd,
    load_subtitles,
    make_sections,
    prepare_source,
    probe_duration,
    save_scanner_outputs,
)
from .scenarios import scenario_for
from .teacher import Teacher
from .utils import atomic_write_json, atomic_write_text, format_timestamp, run_command, safe_filename, safe_slug, sha256_file, short_course_title
from .visual import OCRRunner


Progress = Callable[[str, float], None]


class Orchestrator:
    def __init__(self, settings: Settings, *, llm: OpenAICompatibleClient | None = None, profile: ProfileStore | None = None, progress: Progress | None = None):
        self.settings = settings
        self.llm = llm or OpenAICompatibleClient(settings)
        self.profile = profile or ProfileStore(settings)
        self.progress = progress
        self.ocr = OCRRunner(enabled=settings.enable_ocr)
        # One shared vision client for curator, teacher and critic. Only created when
        # vision is configured, so the degraded path never opens a useless connection.
        self.vision_llm = OpenAICompatibleClient.for_vision(settings) if settings.vision_configured else None
        # Durable facts behind "it knows me". Lazy connection; a broken archive
        # must never stop a run, so every method degrades to an empty result.
        self.archive = Archive(settings)

    def run_quick(
        self,
        source: str,
        *,
        start: float = 0.0,
        duration: float = 180.0,
        cookies: str | None = None,
        cookies_from_browser: str | None = None,
        run_id: str | None = None,
    ) -> RunResult:
        """Process only a short window so the learner does not wait for a full long video."""
        start = max(0.0, float(start))
        duration = max(30.0, min(float(duration), 900.0))
        quick_id = run_id or f"quick_{safe_slug(Path(source).stem if not source.lower().startswith('http') else source, 'clip')[:24]}_{int(start)}_{int(duration)}_{datetime.now().strftime('%H%M%S_%f')}"
        old_beam = self.settings.whisper_beam_size
        self.settings.whisper_beam_size = 1
        try:
            if source.lower().startswith("http"):
                section = f"*{format_timestamp(start)}-{format_timestamp(start + duration)}"
                return self.run(source, cookies=cookies, cookies_from_browser=cookies_from_browser, run_id=quick_id, download_sections=section)
            source_path = Path(source)
            if not source_path.exists() or not source_path.is_file():
                raise FileNotFoundError(f"找不到本地视频：{source}")
            quick_dir = self.settings.data_dir / "quick"
            quick_dir.mkdir(parents=True, exist_ok=True)
            clip = quick_dir / f"{safe_slug(source_path.stem, 'clip')}_{int(start)}_{int(duration)}.mp4"
            if not clip.exists():
                args = [
                    "-y",
                    "-ss",
                    str(start),
                    "-i",
                    str(source_path),
                    "-t",
                    str(duration),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "24",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    str(clip),
                ]
                proc = run_command(ffmpeg_cmd(self.settings, *args), timeout=900)
                if proc.returncode != 0 or not clip.exists():
                    raise RuntimeError(f"截取视频片段失败：{(proc.stderr or proc.stdout)[-1200:]}")
            return self.run(str(clip), run_id=quick_id)
        finally:
            self.settings.whisper_beam_size = old_beam

    def close(self) -> None:
        self.llm.close()
        self.profile.close()
        if self.vision_llm is not None:
            self.vision_llm.close()
        self.archive.close()

    def _style_context(self, learner: dict[str, Any], hints: tuple[str, ...] = ()) -> str:
        """One implementation for every path; see archive.teaching_context."""
        if not scenario_for(self.settings).uses_learner:
            return ""
        return teaching_context(self.archive, learner, hints)

    def _record_archive(self, video_info: dict[str, Any], sections: list[SectionSpec]) -> None:
        if not self.archive.available():
            return
        video_id = str(video_info.get("video_id") or video_info.get("bvid") or "")
        if not video_id:
            return
        try:
            self.archive.record_video(
                video_id,
                title=str(video_info.get("title") or ""),
                duration=float(video_info.get("duration") or 0),
                source=str(video_info.get("source_url") or video_info.get("local_source") or ""),
            )
            self.archive.record_sections(
                video_id,
                [
                    {"section_key": s.id, "title": s.title_hint, "start": s.start, "end": s.end}
                    for s in sections
                ],
            )
        except Exception:
            pass

    def _report(self, message: str, progress: float) -> None:
        if self.progress:
            self.progress(message, progress)

    def _token_usage(self) -> dict[str, Any]:
        """Sum provider-reported usage across the text and vision clients.

        Cost is list-price arithmetic, not a bill: cache hits, free quota and
        tiered pricing are not modelled.
        """
        total = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        for client in (self.llm, self.vision_llm):
            usage = getattr(client, "usage", None)
            if not isinstance(usage, dict):
                continue
            for key in total:
                total[key] += int(usage.get(key, 0) or 0)
        total["estimated_cost_cny"] = round(
            total["prompt_tokens"] / 1_000_000 * self.settings.price_input_per_million
            + total["completion_tokens"] / 1_000_000 * self.settings.price_output_per_million,
            4,
        )
        total["price_per_million"] = {
            "input": self.settings.price_input_per_million,
            "output": self.settings.price_output_per_million,
        }
        return total

    def run(self, source: str, *, subtitle_path: str | None = None, cookies: str | None = None, cookies_from_browser: str | None = None, run_id: str | None = None, download_sections: str | None = None) -> RunResult:
        started = time.time()
        scenario = scenario_for(self.settings)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        default_id = f"{stamp}_{safe_slug(Path(source).stem if not source.lower().startswith('http') else source, 'run')[:36]}"
        run_id = safe_slug(run_id or default_id, "run")
        work_dir = self.settings.data_dir / "videos" / run_id
        if work_dir.exists():
            backup = work_dir.parent / f"{run_id}.bak-{stamp}-{int(time.time() * 1000) % 1000000:06d}"
            shutil.move(str(work_dir), str(backup))
        work_dir.mkdir(parents=True, exist_ok=True)
        state = {"run_id": run_id, "source": source, "status": "running", "started_at": datetime.now().isoformat(timespec="seconds"), "stages": []}
        atomic_write_json(work_dir / "run.json", state)
        warnings: list[str] = []
        if not self.llm.available():
            # Record the failure before raising: a background job that dies without
            # state leaves the UI stuck on "starting" forever.
            error = "文本模型没有配置。请设置 CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY，或在 CSGClaw 运行时使用本地 bridge。"
            state.update({"status": "failed", "finished_at": datetime.now().isoformat(timespec="seconds"), "error": error, "warnings": warnings})
            atomic_write_json(work_dir / "run.json", state)
            raise RuntimeError(error)
        try:
            self._report("读取视频和字幕", 0.03)
            video_info = prepare_source(
                source,
                work_dir,
                self.settings,
                subtitle_path=subtitle_path,
                cookies=cookies,
                cookies_from_browser=cookies_from_browser,
                download_sections=download_sections,
            )
            warnings.extend(video_info.get("warnings", []))
            video_path = video_info["video_path"]
            duration = probe_duration(video_path, self.settings)
            video_info["duration"] = round(duration, 3)
            cues, subtitle_meta = load_subtitles(
                video_info,
                self.settings,
                progress=lambda value: self._report(f"本地转写中 {int(value * 100)}%", 0.03 + 0.08 * value),
                scenario=scenario,
            )
            sections = make_sections(cues, self.settings.section_target_seconds, self.settings.max_section_seconds)
            if not sections:
                raise RuntimeError("字幕为空，无法切分章节")
            save_scanner_outputs(work_dir, video_info, cues, sections, [], subtitle_meta)
            self._report(f"切出 {len(sections)} 节", 0.12)
            candidates: list[FrameCandidate] = []
            decisions: list[CurationDecision] = []
            approved: list[dict[str, Any]] = []
            metrics: dict[str, Any] = {}
            if self.settings.capture_frames:
                candidates = extract_frames(video_path, work_dir / "candidate_frames", self.settings, duration, ocr=self.ocr)
                uncertain = sum(1 for c in candidates if c.timestamp_uncertain)
                if uncertain:
                    warnings.append(f"{uncertain} 张场景截图的时间戳是推算值（ffmpeg 输出的 pts 数与文件数不一致），跳到这些图时可能有偏移。")
                save_scanner_outputs(work_dir, video_info, cues, sections, candidates, subtitle_meta)
                self._report(f"抽到 {len(candidates)} 张候选帧，开始审核", 0.28)
                curator = Curator(self.settings, self.llm, self.ocr, vision_llm=self.vision_llm)
                try:
                    decisions = curator.review_frames(
                        candidates, cues, video_path=video_path, work_dir=work_dir / "retry_frames", progress=lambda m, p: self._report(m, 0.28 + 0.32 * p)
                    )
                finally:
                    curator.close()
                metrics = save_curation(work_dir, decisions)
                approved = self._materialize_approved(work_dir, decisions, candidates)
                warnings.extend(self._quality_warnings(metrics, approved, sections))
                self._report(f"审核完成：{len(approved)} 张可用图，开始逐节生成", 0.62)
            else:
                # Measured cost of the old path: three frames, seven minutes, two
                # unreadable board photos. The transcript already carried everything
                # they showed, so the whole stage was subtracted rather than tuned.
                self._report("跳过视频截图：图改由笔记内容渲染", 0.30)
                metrics = {"total": 0, "keep": 0, "drop": 0, "retry_exhausted": 0, "retry_rounds": 0, "unreviewed": 0, "review_modes": {}, "retry_decisions": 0, "retry_successes": 0, "retry_success_rate": None, "manual_image_usefulness_required": False, "note": "本次未抽帧，图片由笔记内容渲染生成。"}
            learner = self.profile.get()
            compact = self.settings.compact_note_mode and duration <= self.settings.compact_note_max_seconds
            if compact:
                self._report("生成整课紧凑笔记", 0.62)
                drafts, critic_reports = self._generate_compact_note(video_info, sections, approved, learner, work_dir, duration)
            else:
                # Long content falls back to one section at a time. Every scenario
                # now carries its own per-section skeleton, so this is a change of
                # granularity, not a change of document shape.
                if scenario.warns_on_section_fallback:
                    warnings.append(
                        f"这次内容 {duration / 60:.0f} 分钟，超过紧凑模式上限 "
                        f"{self.settings.compact_note_max_seconds / 60:.0f} 分钟，按逐节生成。"
                    )
                drafts, critic_reports = self._generate_sections(sections, approved, learner, work_dir)
            self._report("汇总笔记与质检报告", 0.93)
            self._record_archive(video_info, sections)
            note_path, timeline_path, report_path = self._finalize(work_dir, video_info, cues, sections, drafts, critic_reports, decisions, approved, metrics, warnings, started, learner=learner)
            # The note is on disk now; cleaning must never be able to lose it.
            # Only rebuildable intermediates and old run caches are touched.
            try:
                from .maintenance import cleanup_after_run

                cleanup_summary = cleanup_after_run(self.settings, work_dir)
            except Exception as exc:
                cleanup_summary = {"error": f"{type(exc).__name__}: {exc}"}
                warnings.append(f"缓存清理失败（不影响笔记）：{type(exc).__name__}: {exc}")
            if cleanup_summary:
                try:
                    report_data = json.loads(report_path.read_text(encoding="utf-8"))
                    report_data["cleanup"] = cleanup_summary
                    report_data["warnings"] = warnings
                    atomic_write_json(report_path, report_data)
                except Exception:
                    pass
            state.update({"status": "completed", "finished_at": datetime.now().isoformat(timespec="seconds"), "note": str(note_path), "report": str(report_path), "warnings": warnings, "usage": self._token_usage()})
            atomic_write_json(work_dir / "run.json", state)
            self._report("完成", 1.0)
            return RunResult(run_id=run_id, work_dir=str(work_dir), note_path=str(note_path), timeline_path=str(timeline_path), report_path=str(report_path), warnings=warnings)
        except Exception as exc:
            state.update({"status": "failed", "finished_at": datetime.now().isoformat(timespec="seconds"), "error": f"{type(exc).__name__}: {exc}", "warnings": warnings})
            atomic_write_json(work_dir / "run.json", state)
            raise


    def _materialize_approved(self, work_dir: Path, decisions: list[CurationDecision], candidates: list[FrameCandidate]) -> list[dict[str, Any]]:
        images_dir = work_dir / "images"
        if images_dir.exists():
            shutil.rmtree(images_dir)
        images_dir.mkdir(parents=True, exist_ok=True)
        approved: list[dict[str, Any]] = []
        for index, decision in enumerate([d for d in decisions if d.verdict == "keep"], 1):
            src = decision.source_path
            if not src or not Path(src).exists():
                matches = [c for c in candidates if c.path == decision.source_path or Path(c.path).name == decision.frame]
                src = matches[0].path if len(matches) == 1 else ""
            if not src:
                continue
            source = Path(src)
            stamp = format_timestamp(decision.t).replace(":", "")
            suffix = source.suffix.lower() if source.suffix.lower() in {".jpg", ".jpeg", ".png"} else ".jpg"
            name = f"approved_{stamp}_{index:02d}{suffix}"
            target = images_dir / name
            shutil.copy2(source, target)
            frame = next((c for c in candidates if c.path == src), None)
            approved.append(
                {
                    "frame": decision.frame,
                    "path": str(source),
                    "source_path": str(source),
                    "markdown_path": f"images/{name}",
                    "t": decision.t,
                    "time": format_timestamp(decision.t),
                    "caption_hint": decision.caption_hint,
                    "reason": decision.reason,
                    "content_type": decision.content_type,
                    "review_mode": decision.review_mode,
                    "ocr_text": decision.ocr_text or (frame.ocr_text if frame else ""),
                    "ocr_confidence": decision.ocr_confidence or (frame.ocr_confidence if frame else 0.0),
                    "sharpness": decision.sharpness or (frame.sharpness if frame else 0.0),
                    "sha256": sha256_file(target),
                }
            )
        atomic_write_json(work_dir / "approved_frames.json", approved)
        return approved

    def _quality_warnings(self, metrics: dict[str, Any], approved: list[dict[str, Any]], sections: list[SectionSpec]) -> list[str]:
        warnings: list[str] = []
        if not approved:
            warnings.append("没有任何图片通过审核；笔记会继续生成，但配图为空。")
        if metrics.get("unreviewed", 0):
            warnings.append(f"{metrics['unreviewed']} 张图的审核状态为 unreviewed，未作为默认配图。")
        if not self.settings.vision_configured:
            warnings.append("未配置视觉模型，审图使用 OCR/文本证据 + 本地 CV；配图有用率必须人工验收，不能把本地规则当成多模态审图。")
        if self.ocr and not self.ocr.available:
            warnings.append(f"本地 OCR 未就绪：{self.ocr.error or 'unknown'}；审图会退化为版面规则。")
        if sections and approved:
            covered = 0
            for section in sections:
                if any(section.start - 20 <= float(f["t"]) <= section.end + 20 for f in approved):
                    covered += 1
            if covered < len(sections):
                warnings.append(f"{len(sections) - covered}/{len(sections)} 节附近没有可用截图。")
        return warnings


    def _generate_compact_note(
        self,
        video_info: dict[str, Any],
        sections: list[SectionSpec],
        approved: list[dict[str, Any]],
        learner: dict[str, Any],
        work_dir: Path,
        duration: float,
    ) -> tuple[list[SectionDraft], list[dict[str, Any]]]:
        teacher = Teacher(self.settings, self.llm, self.vision_llm)
        supervisor = NoteSupervisor(self.settings, teacher)
        style_context = self._style_context(learner, tuple(s.title_hint for s in sections[:4]))
        draft, report = supervisor.generate(
            video_title=str(video_info.get("title") or video_info.get("video_id") or "本课"),
            duration=duration,
            sections=sections,
            approved_frames=approved,
            learner=learner,
            progress=lambda message, value: self._report(message, min(0.88, value)),
            style_context=style_context,
        )
        draft_dir = work_dir / "draft_sections"
        draft_dir.mkdir(parents=True, exist_ok=True)
        self._write_draft(draft_dir, draft)
        return [draft], [report]

    def _generate_sections(self, sections: list[SectionSpec], approved: list[dict[str, Any]], learner: dict[str, Any], work_dir: Path) -> tuple[list[SectionDraft], list[dict[str, Any]]]:
        teacher = Teacher(self.settings, self.llm, self.vision_llm)
        critic = Critic(self.settings, self.vision_llm)
        scenario = scenario_for(self.settings)
        drafts: list[SectionDraft] = []
        reports: list[dict[str, Any]] = []
        previous_title = ""
        draft_dir = work_dir / "draft_sections"
        draft_dir.mkdir(parents=True, exist_ok=True)
        total = max(1, len(sections))
        for index, section in enumerate(sections):
            self._report(f"写第 {index + 1}/{total} 节", 0.62 + 0.28 * (index / total))
            near = [f for f in approved if section.start - 20 <= float(f["t"]) <= section.end + 20]
            near = sorted(near, key=lambda f: abs(float(f["t"]) - section.start))[:3]
            if index == 0 and not self.llm.available():
                raise LLMError("讲师模型不可用")
            style_context = self._style_context(learner, (section.title_hint,))
            try:
                draft = teacher.generate(section, near, learner, previous_title=previous_title, style_context=style_context, scenario=scenario)
            except Exception as exc:
                if index == 0:
                    raise RuntimeError(f"第一节生成失败，已停止，不输出残缺笔记：{type(exc).__name__}: {exc}") from exc
                draft = SectionDraft(
                    id=section.id,
                    index=section.index,
                    title=section.title_hint or f"第 {section.index} 节",
                    start=section.start,
                    end=section.end,
                    markdown=f"## {section.title_hint or f'第 {section.index} 节'}        [{format_timestamp(section.start)}]\n\n> ⚠️ 本节生成失败：{type(exc).__name__}: {exc}\n\n**本节字幕摘录（未经模型改写）**\n\n{section.transcript[:2500]}\n",
                    frames=[],
                )
                draft.critic = {
                    "section": section.id,
                    "checks": {"structure_complete": False, "code_compiles": None, "errors_are_real": True, "images_match_text": True, "no_spoiler_beyond_section": None, "no_ai_boilerplate": True, "respects_learner_profile": False},
                    "verdict": "revise",
                    "issues": [f"生成失败：{type(exc).__name__}: {exc}"],
                    "warnings": ["本节是明确的降级摘录，不是完整笔记。"],
                    "review_mode": "fallback",
                }
                reports.append(draft.critic)
                drafts.append(draft)
                self._write_draft(draft_dir, draft)
                continue
            report = critic.review(draft, section, learner, frame_evidence=near, scenario=scenario)
            revisions = 0
            while report.get("verdict") == "revise" and revisions < 2:
                revisions += 1
                self._report(f"第 {index + 1} 节质检打回，第 {revisions} 轮修订", 0.62 + 0.28 * (index / total))
                try:
                    draft = teacher.generate(section, near, learner, previous_title=previous_title, revision_notes=report.get("issues", []), style_context=style_context, scenario=scenario)
                    draft.revisions = revisions
                    report = critic.review(draft, section, learner, frame_evidence=near, scenario=scenario)
                except Exception as exc:
                    report = dict(report)
                    report["issues"] = list(report.get("issues", [])) + [f"修订失败：{type(exc).__name__}: {exc}"]
                    break
            draft.critic = report
            drafts.append(draft)
            reports.append(report)
            previous_title = draft.title
            self._write_draft(draft_dir, draft)
        self._report("逐节生成完成", 0.9)
        return drafts, reports

    def _write_draft(self, draft_dir: Path, draft: SectionDraft) -> None:
        atomic_write_text(draft_dir / f"{draft.id}.md", draft.markdown)
        atomic_write_json(draft_dir / f"{draft.id}.json", draft.to_dict())


    def _finalize(
        self,
        work_dir: Path,
        video_info: dict[str, Any],
        cues: list[Any],
        sections: list[SectionSpec],
        drafts: list[SectionDraft],
        critic_reports: list[dict[str, Any]],
        decisions: list[CurationDecision],
        approved: list[dict[str, Any]],
        metrics: dict[str, Any],
        warnings: list[str],
        started: float,
        learner: dict[str, Any] | None = None,
    ) -> tuple[Path, Path, Path]:
        scenario = scenario_for(self.settings)
        note_path = work_dir / "note.md"
        timeline_path = work_dir / "timeline.json"
        report_path = work_dir / "report.json"
        # Per-section meeting runs never see the compact prompt's final 待办
        # section. Collect each slice's checkbox items before building the note,
        # so an empty result can be rendered as a warning instead of silently
        # reporting "zero actions" for what was actually a long meeting.
        section_actions: list[dict[str, str]] = []
        if scenario.wants_actions and note_mode(drafts) == "sections":
            from .actions import collect_actions_from_drafts

            section_actions = collect_actions_from_drafts(drafts)
            if not section_actions:
                warnings.append(
                    "本次内容较长、按逐节生成，没有从各段汇总到明确认领的待办；"
                    "若会上确实有分工，请对照录音人工补一下。"
                )
        note = self._build_note(video_info, sections, drafts, critic_reports, metrics, warnings)
        note = self._audit_note_images(note, approved)
        if section_actions:
            from .actions import has_section, render_actions_section

            if not has_section(note):
                note = note.rstrip() + "\n\n" + render_actions_section(section_actions) + "\n"
        # Long course runs are per-section slices and otherwise end without the
        # compact note's final 易错点/练习. Aggregate traps deterministically and
        # synthesize one cross-section exercise; failures degrade to a warning.
        closing_info: dict[str, Any] | None = None
        closing_spec = getattr(scenario, "closing", None)
        if closing_spec is not None and note_mode(drafts) == "sections":
            note, closing_info = self._apply_section_closing(
                note,
                drafts,
                video_info=video_info,
                learner=learner or {},
                warnings=warnings,
                scenario=scenario,
            )
        atomic_write_text(note_path, note)
        # Running and rendering code is a course-only step. A minute that happened
        # to contain a pasted command should not spawn a go run or a code picture.
        if self.settings.execute_code and scenario.wants_code:
            try:
                from .code_runner import append_go_outputs

                warnings.extend(append_go_outputs(note_path))
            except Exception as exc:
                warnings.append(f"示例代码运行失败：{type(exc).__name__}: {exc}")
        if self.settings.render_figures and scenario.wants_code:
            try:
                from .figures import render_note_figures

                made = render_note_figures(note_path, work_dir)
                if made:
                    warnings.append(f"已把 {len(made)} 段核心代码渲染成图（不是视频截图）。")
            except Exception as exc:
                warnings.append(f"代码图渲染失败：{type(exc).__name__}: {exc}")
        # Fill the figure count the reader sees, after the figures actually exist.
        final = note_path.read_text(encoding="utf-8")
        visible = len(re.findall(r"!\[.*?\]\(([^)\n]+)\)", final))
        if "__FIGURES__" in final:
            atomic_write_text(note_path, final.replace("__FIGURES__", str(visible)))
        # The note is readable prose; this is the same content as data. Only the
        # meeting scenario declares a 待办 section, so only it gets an action list:
        # training's 上手练习 is an exercise, not something someone owes you.
        actions_path = work_dir / "actions.json"
        actions: list[dict[str, str]] = []
        if scenario.wants_actions:
            from .actions import extract_actions, write_actions

            actions = extract_actions(note_path.read_text(encoding="utf-8"))
            write_actions(actions_path, scenario.key, actions)
        # Word is what people actually read on; the markdown stays the source of truth.
        docx_path = work_dir / "note.docx"
        try:
            from .docx_export import note_to_docx

            note_to_docx(note_path, docx_path)
            docx_error = ""
        except Exception as exc:
            docx_error = f"{type(exc).__name__}: {exc}"
            warnings.append(f"Word 导出失败：{docx_error}")
        # Keep the stable internal name for the UI, and give the reader a copy
        # named after the actual lecture instead of a generic `note.docx`.
        named_docx: Path | None = None
        course_title = short_course_title(str(video_info.get("title") or ""))
        if docx_path.exists() and course_title:
            try:
                named_docx = work_dir / f"{safe_filename(course_title, scenario.label)[:60]}.docx"
                shutil.copy2(docx_path, named_docx)
            except OSError as exc:
                warnings.append(f"课堂名副本导出失败：{type(exc).__name__}: {exc}")
        timeline = self._build_timeline(work_dir, video_info, sections, drafts, decisions, approved)
        atomic_write_json(timeline_path, timeline)
        critic_summary = summary_checks(critic_reports)
        report = {
            "run_id": work_dir.name,
            "status": "completed",
            # Which document shape produced this run. Without it a reader can only
            # guess from the prose, and the UI cannot group runs by type.
            "scenario": scenario.key,
            "scenario_label": scenario.label,
            "quality_status": quality_status(critic_summary, metrics),
            # A pass is a structural/code/explicit-error verdict, not proof that
            # every conceptual sentence is true. Keep the scope visible.
            "quality_scope": QUALITY_SCOPE,
            "grounding": grounding_summary(critic_reports, len(cues)),
            "source": video_info,
            "models": {"text": self.settings.text_model, "vision": self.settings.vision_model if self.settings.vision_configured else ""},
            "subtitle": {"cue_count": len(cues), "sections": len(sections)},
            "note_mode": note_mode(drafts),
            "timeline_sections": len(sections),
            "curation": metrics,
            "critic": critic_summary,
            "critic_reports": critic_reports,
            "approved_frames": len(approved),
            # ``null`` means "this document type has no action list", which is
            # different from a meeting that ended with zero action items.
            "actions": len(actions) if scenario.wants_actions else None,
            # What the long-note closing aggregation did; null for compact runs
            # and scenarios without a closing spec (meetings/training).
            "section_closing": closing_info,
            "note_docx": str(docx_path) if docx_path.exists() else "",
            "note_docx_named": str(named_docx) if named_docx and named_docx.exists() else "",
            "note_docx_error": docx_error,
            "warnings": warnings,
            "token_usage": self._token_usage(),
            "llm_timing": list(getattr(self.llm, "timings", [])),
            "elapsed_seconds": round(time.time() - started, 2),
            "manual_metrics_pending": manual_metrics_pending(),
            "files": {
                "note": str(note_path),
                "timeline": str(timeline_path),
                "curation": str(work_dir / "curation.json"),
                "approved_frames": str(work_dir / "approved_frames.json"),
                "actions": str(actions_path) if actions_path.exists() else "",
                "sha256_note": sha256_file(note_path),
                "sha256_timeline": sha256_file(timeline_path),
            },
        }
        atomic_write_json(report_path, report)
        return note_path, timeline_path, report_path

    def _build_timeline(self, work_dir: Path, video_info: dict[str, Any], sections: list[SectionSpec], drafts: list[SectionDraft], decisions: list[CurationDecision], approved: list[dict[str, Any]]) -> dict[str, Any]:
        section_frames: list[dict[str, Any]] = []
        compact = len(drafts) == 1 and drafts[0].id == "overview"
        if compact:
            overview = drafts[0]
            for section in sections:
                frames = [f for f in approved if section.start - 20 <= float(f["t"]) <= section.end + 20]
                section_frames.append(
                    {
                        "id": section.id,
                        "title": section.title_hint,
                        "start": section.start,
                        "end": section.end,
                        "markdown": "",
                        "frames": [
                            {
                                "file": f["markdown_path"],
                                "t": f["t"],
                                "caption": f.get("caption_hint", ""),
                                "reason": f.get("reason", ""),
                                "review_mode": f.get("review_mode", ""),
                                "content_type": f.get("content_type", ""),
                                "used": f["markdown_path"] in overview.markdown,
                            }
                            for f in frames
                        ],
                        "critic_verdict": overview.critic.get("verdict", "unknown"),
                    }
                )
            return {
                "run_id": work_dir.name,
                "video_id": video_info.get("video_id", ""),
                "title": video_info.get("title", ""),
                "source_url": video_info.get("source_url", ""),
                "bvid": video_info.get("bvid", ""),
                "local_video": video_info.get("local_source", ""),
                "video_path": video_info.get("video_path", ""),
                "duration": video_info.get("duration", 0),
                "sections": section_frames,
                "approved": approved,
                "dropped": [d.to_dict() for d in decisions if d.verdict == "drop"],
                "unreviewed": [d.to_dict() for d in decisions if d.verdict == "unreviewed"],
                "warnings": video_info.get("warnings", []),
            }
        for draft in drafts:
            frames = [f for f in approved if draft.start - 20 <= float(f["t"]) <= draft.end + 20]
            section_frames.append(
                {
                    "id": draft.id,
                    "title": draft.title,
                    "start": draft.start,
                    "end": draft.end,
                    "markdown": f"#section_{draft.index:03d}",
                    "frames": [
                        {
                            "file": f["markdown_path"],
                            "t": f["t"],
                            "caption": f.get("caption_hint", ""),
                            "reason": f.get("reason", ""),
                            "review_mode": f.get("review_mode", ""),
                            "content_type": f.get("content_type", ""),
                            "used": f["markdown_path"] in draft.markdown,
                        }
                        for f in frames
                    ],
                    "critic_verdict": draft.critic.get("verdict", "unknown"),
                }
            )
        dropped = []
        unreviewed = []
        for decision in decisions:
            item = decision.to_dict()
            item["display_path"] = self._find_frame_display_path(work_dir, decision)
            if decision.verdict == "drop":
                dropped.append(item)
            elif decision.verdict == "unreviewed":
                unreviewed.append(item)
        return {
            "run_id": work_dir.name,
            "video_id": video_info.get("video_id", ""),
            "title": video_info.get("title", ""),
            "source_url": video_info.get("source_url", ""),
            "bvid": video_info.get("bvid", ""),
            "local_video": video_info.get("local_source", ""),
            "video_path": video_info.get("video_path", ""),
            "duration": video_info.get("duration", 0),
            "sections": section_frames,
            "approved": approved,
            "dropped": dropped,
            "unreviewed": unreviewed,
            "warnings": video_info.get("warnings", []),
        }

    def _find_frame_display_path(self, work_dir: Path, decision: CurationDecision) -> str:
        if decision.source_path:
            try:
                return str(Path(decision.source_path).resolve().relative_to(work_dir.resolve())).replace("\\", "/")
            except ValueError:
                pass
        matches = [p for p in work_dir.rglob(decision.frame) if p.is_file()]
        if len(matches) == 1:
            try:
                return str(matches[0].relative_to(work_dir)).replace("\\", "/")
            except ValueError:
                return str(matches[0])
        return ""

    def _apply_section_closing(
        self,
        note: str,
        drafts: list[SectionDraft],
        *,
        video_info: dict[str, Any],
        learner: dict[str, Any],
        warnings: list[str],
        scenario: Any,
    ) -> tuple[str, dict[str, Any]]:
        """Append cross-section reader summaries to an assembled long note."""
        spec = scenario.closing
        info: dict[str, Any] = {"pitfalls": 0, "exercise": "skipped"}

        if spec.aggregate_title and spec.aggregate_labels:
            # A model that already emitted a top-level summary means do not duplicate.
            if not has_section_containing(note, spec.aggregate_title):
                items = collect_labeled_blocks(drafts, spec.aggregate_labels)
                if items:
                    section_md = render_labeled_section(items, spec.aggregate_title)
                    note = insert_before_heading(note, section_md)
                    info["pitfalls"] = len(items)

        if not spec.synthesize_title:
            return note, info

        if has_section_containing(note, spec.synthesize_title):
            info["exercise"] = "present"
            return note, info

        if self.llm is None or not self.llm.available():
            # Unit tests and offline runs reach this; the per-section 试一试 blocks remain.
            info["exercise"] = "unavailable"
            return note, info

        try:
            material = synthesis_material(drafts)
            hints = tuple(str(getattr(draft, "title", "") or "") for draft in drafts[:6])
            style_context = self._style_context(learner, hints)
            teacher = Teacher(self.settings, self.llm, self.vision_llm)
            body = teacher.synthesize_exercise(
                video_title=short_course_title(str(video_info.get("title") or "")),
                material=material,
                learner=learner,
                style_context=style_context,
                scenario=scenario,
            )
            body = strip_section_heading(body, spec.synthesize_title)
            if not body:
                info["exercise"] = "empty"
                return note, info
            section_md = f"## {spec.synthesize_title}\n\n{body}"
            note = insert_before_heading(note, section_md)
            info["exercise"] = "generated"
        except Exception as exc:
            info["exercise"] = "failed"
            warnings.append(
                f"综合练习生成失败：{type(exc).__name__}: {exc}；各节“试一试”仍保留。"
            )
        return note, info

    def _audit_note_images(self, note: str, approved: list[dict[str, Any]]) -> str:
        allowed = {str(f.get("markdown_path", "")) for f in approved if f.get("markdown_path")}

        def repl(match: re.Match[str]) -> str:
            return match.group(0) if match.group(1).strip() in allowed else ""

        return re.sub(r"!\[.*?\]\(([^)\n]+)\)", repl, note)

    def _build_note(self, video_info: dict[str, Any], sections: list[SectionSpec], drafts: list[SectionDraft], critic_reports: list[dict[str, Any]], metrics: dict[str, Any], warnings: list[str]) -> str:
        if len(drafts) == 1 and drafts[0].id == "overview":
            draft = drafts[0]
            # A note a student reads should not end with machine status. The
            # quality verdict lives in report.json; warnings that change what
            # the note means are still worth surfacing.
            lines = [draft.markdown.strip()]
            useful = [w for w in warnings if not w.startswith("yt-dlp") and "Subtitles are only available" not in w]
            for warning in useful:
                lines += ["", f"> 注意：{warning}"]
            return "\n".join(lines).strip() + "\n"
        title = video_info.get("title") or "视频笔记"
        lines = [
            f"# {title} · ClassMate 笔记",
            "",
            f"> 来源：{video_info.get('source_url') or video_info.get('local_source') or '本地视频'}",
            f"> 视频：{video_info.get('video_id', '')} · 总时长 {format_timestamp(float(video_info.get('duration', 0) or 0))}",
            f"> 审图模式：{json.dumps(metrics.get('review_modes', {}), ensure_ascii=False)}",
            f"> 自动质检：{sum(1 for r in critic_reports if r.get('verdict') == 'pass')}/{len(critic_reports)} 节通过",
            "",
        ]
        if warnings:
            lines += ["> [!WARNING]", "> 本次运行有需要人工确认的地方："] + [f"> - {w}" for w in warnings] + [""]
        lines += ["## 目录", ""]
        for draft in drafts:
            lines.append(f"- [{format_timestamp(draft.start)} {draft.title}](#section_{draft.index:03d})")
        lines.append("")
        for draft in drafts:
            report = draft.critic
            if report.get("verdict") != "pass":
                issues = "；".join(report.get("issues", [])[:3])
                lines += [f"> ⚠️ 本节自动质检未通过：{issues or '需人工复核'}", ""]
            lines.append(f'<a id="section_{draft.index:03d}"></a>')
            lines.append(draft.markdown.strip())
            lines.append("")
            lines.append("---")
            lines.append("")
        summary = summary_checks(critic_reports)
        lines += [
            "## 自动质检与边界",
            "",
            f"- 节数：{summary['sections']}",
            f"- Critic 一次/最终通过：{summary['pass']} 节（{summary['pass_rate']:.0%}）",
            f"- 审图：keep {metrics.get('keep', 0)} / drop {metrics.get('drop', 0)} / unreviewed {metrics.get('unreviewed', 0)}；retry 成功率 {metrics.get('retry_success_rate') if metrics.get('retry_success_rate') is not None else '暂无'}",
            "- 这份报告只能证明代码、结构、报错原文和图片引用做过自动检查；配图有用率、误杀率、用户满意度仍必须人工测量。",
            "",
            "> ClassMate 不会把未测出来的数字写成简历数字。人工验收请打开 `report.json`、`approved_frames.json` 和 `curation.json`。",
        ]
        return "\n".join(lines).strip() + "\n"


def list_runs(settings: Settings) -> list[dict[str, Any]]:
    """Learner-facing run list: real lessons only, one per lesson.

    Test attempts have no note and no active job, so they never reach the
    picker. Retries of the same video collapse to the best attempt; raw counts
    remain available on disk for debugging.
    """
    root = settings.data_dir / "videos"
    if not root.exists():
        return []
    runs = []
    for path in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_dir() or ".bak-" in path.name:
            continue
        state = {}
        try:
            state = json.loads((path / "run.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        if not isinstance(state, dict):
            state = {}
        status = str(state.get("status") or "unknown")
        note_path = path / "note.md"
        has_note = note_path.exists()
        if status not in {"running", "starting"} and not has_note:
            continue
        timeline: dict[str, Any] = {}
        try:
            loaded = json.loads((path / "timeline.json").read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                timeline = loaded
        except Exception:
            pass
        runs.append(
            {
                "run_id": path.name,
                "work_dir": str(path),
                "status": status,
                "title": _run_title(path, state),
                "note": str(note_path) if has_note else "",
                "modified": path.stat().st_mtime,
                "source_url": str(timeline.get("source_url") or ""),
                "bvid": str(timeline.get("bvid") or ""),
                "video_id": str(timeline.get("video_id") or ""),
                "local_video": str(timeline.get("local_video") or ""),
            }
        )
    return pick_best_runs(runs)


def _run_title(path: Path, state: dict[str, Any]) -> str:
    """Human-readable label for pickers: video title, not the hash-like run id."""
    try:
        timeline = json.loads((path / "timeline.json").read_text(encoding="utf-8"))
        title = str(timeline.get("title") or "").strip()
        if title:
            return title
    except Exception:
        pass
    source = state.get("source") if isinstance(state, dict) else None
    if source:
        return Path(str(source)).stem or path.name
    return path.name
