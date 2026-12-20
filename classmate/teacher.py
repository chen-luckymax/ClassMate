from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import Settings
from .llm import LLMError, OpenAICompatibleClient, vision_message_with_images
from .models import CurationDecision, SectionDraft, SectionSpec
from .prompts import (
    COURSE_EXERCISE_SYNTH_SYSTEM,
    EXERCISE_GRADE_SYSTEM,
    GENERAL_EXERCISE_SYNTH_SYSTEM,
    OPEN_EXERCISE_GRADE_SYSTEM,
    compact_teacher_user_prompt,
    exercise_grade_user_prompt,
    exercise_synthesis_user_prompt,
    open_exercise_grade_user_prompt,
    teacher_user_prompt,
)
from .scenarios import NoteScenario, scenario_for
from .utils import apply_term_fixes, format_timestamp, short_course_title

# A grading answer is one short JSON object, not a lecture note. Cap the output
# budget and give the call a short timeout with no retry: a judge that fails
# once falls back to the deterministic execution signal instead of doubling
# latency. The JSON carries a short feedback (≤80 字), a short error_kind and a
# ≤40 字 cause, so 200 tokens leaves headroom without truncating the object.
GRADE_MAX_TOKENS_CAP = 260
GRADE_TIMEOUT = 30.0


class Teacher:
    def __init__(self, settings: Settings, llm: OpenAICompatibleClient | None, vision_llm: OpenAICompatibleClient | None = None):
        self.settings = settings
        self.llm = llm
        self.vision_llm = vision_llm

    def _vision_ready(self) -> bool:
        return bool(self.vision_llm is not None and self.settings.vision_configured)

    def _user_message(self, prompt: str, frames: list[dict[str, Any]], max_images: int = 3) -> tuple[dict[str, Any], int]:
        """Attach the actual screenshots when a vision model is configured.

        Without this the teacher writes captions from the reviewer's one-line summary,
        which it cannot verify. With images it describes what is really on screen.
        """
        usable = [
            f
            for f in frames
            if f.get("path") and Path(str(f["path"])).exists()
        ][:max_images]
        if not usable or not self._vision_ready():
            return {"role": "user", "content": prompt}, 0
        images = [
            (
                str(frame["path"]),
                f"图 {index}｜笔记里引用时用这个路径：{frame.get('markdown_path')}｜时间：{frame.get('time', format_timestamp(float(frame.get('t', 0))))}",
            )
            for index, frame in enumerate(usable, 1)
        ]
        text = (
            prompt
            + f"\n\n你现在能直接看到下面 {len(usable)} 张截图。图注必须写你真实看到的内容，"
            + "不要照抄审核员的说明；引用图片时只能使用每张图标注的笔记路径。"
        )
        return vision_message_with_images(text, images), len(usable)

    def _chat(
        self,
        system: str,
        user_message: dict[str, Any],
        *,
        used_images: int,
        max_tokens: int,
        temperature: float,
        timeout: float | None = None,
        retries: int = 1,
    ) -> str:
        assert self.llm is not None
        model = self.settings.vision_model if used_images else self.settings.text_model
        client = self.vision_llm if used_images and self.vision_llm is not None else self.llm
        return client.chat(
            [{"role": "system", "content": system}, user_message],
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout if timeout is not None else max(self.settings.request_timeout, 180.0),
            retries=retries,
        )

    def generate_compact(
        self,
        *,
        video_title: str,
        duration: float,
        sections: list[Any],
        approved_frames: list[dict[str, Any]],
        learner: dict[str, Any],
        previous_note: str = "",
        revision_notes: list[str] | None = None,
        style_context: str = "",
        scenario: NoteScenario | None = None,
    ) -> SectionDraft:
        if not self.llm or not self.llm.available():
            raise LLMError("课堂笔记生成需要文本模型。请先配置模型。")
        scenario = scenario or scenario_for(self.settings)
        # The H1 is the lesson name, not the playlist name. '15.结构体' is what
        # the reader sees in the video list; repeating the whole course title is noise.
        course_title = short_course_title(video_title)
        system = scenario.system_prompt.replace("{这节课在讲什么}", course_title)
        if not scenario.uses_learner:
            # Keeping the profile out of the prompt is not enough: the user
            # message embeds the raw learner JSON, and minutes do not get better
            # by telling the model what this person struggles with in Go.
            learner = {}
        user_message, used_images = self._user_message(
            compact_teacher_user_prompt(
                video_title=course_title,
                duration=duration,
                learner=learner,
                sections=sections,
                approved_frames=approved_frames,
                previous_note=previous_note,
                revision_notes=revision_notes,
                style_context=style_context,
                closing_line=scenario.closing_line,
            ),
            approved_frames,
            max_images=3,
        )
        messages = [
            {"role": "system", "content": system},
            user_message,
        ]
        text = self._chat(
            system,
            user_message,
            used_images=used_images,
            max_tokens=max(4096, int(self.settings.teacher_max_tokens)),
            temperature=0.2,
        )
        markdown, title = normalize_compact_note(text, video_title, approved_frames)
        if scenario.asr_course_terms:
            markdown = apply_term_fixes(markdown, self.settings.term_fixes)
            title = apply_term_fixes(title, self.settings.term_fixes)
        used_paths = set(re.findall(r"!\[.*?\]\(([^)\n]+)\)", markdown))
        used_frames = [f for f in approved_frames if str(f.get("markdown_path", "")) in used_paths]
        return SectionDraft(
            id="overview",
            index=0,
            title=title,
            start=0,
            end=duration,
            markdown=markdown,
            frames=used_frames,
            revisions=len(revision_notes or []),
        )

    def generate(
        self,
        section: SectionSpec,
        approved_frames: list[dict[str, Any]],
        learner: dict[str, Any],
        *,
        previous_title: str = "",
        revision_notes: list[str] | None = None,
        style_context: str = "",
        scenario: NoteScenario | None = None,
    ) -> SectionDraft:
        if not self.llm or not self.llm.available():
            raise LLMError("讲师生成需要文本模型。请先配置 CLASSMATE_LLM_BASE_URL 与 CLASSMATE_LLM_API_KEY。")
        scenario = scenario or scenario_for(self.settings)
        if not scenario.uses_learner:
            # A meeting slice has no student attached. Passing the profile anyway
            # let the model write "this person struggles with Go" into minutes.
            learner = {}
        languages = " / ".join(str(x) for x in learner.get("known_languages", [])) or "暂未记录"
        system = scenario.section_system_prompt.replace("{学生会语言}", languages)
        user_message, used_images = self._user_message(
            teacher_user_prompt(
                learner=learner,
                title_hint=section.title_hint,
                start=section.start,
                end=section.end,
                transcript=section.transcript,
                approved_frames=approved_frames,
                previous_title=previous_title,
                revision_notes=revision_notes,
                style_context=style_context,
            ),
            approved_frames,
            max_images=3,
        )
        text = self._chat(
            system,
            user_message,
            used_images=used_images,
            max_tokens=self.settings.teacher_max_tokens,
            temperature=0.25,
        )
        markdown, title = normalize_teacher_markdown(text, section, approved_frames)
        used_paths = set(re.findall(r"!\[.*?\]\(([^)\n]+)\)", markdown))
        used_frames = [f for f in approved_frames if str(f.get("markdown_path", "")) in used_paths]
        return SectionDraft(
            id=section.id,
            index=section.index,
            title=title,
            start=section.start,
            end=section.end,
            markdown=markdown,
            frames=used_frames,
            revisions=len(revision_notes or []),
        )


    def synthesize_exercise(
        self,
        *,
        video_title: str,
        material: str,
        learner: dict[str, Any] | None = None,
        style_context: str = "",
        scenario: NoteScenario | None = None,
    ) -> str:
        """One cross-section exercise for a long per-section course note."""
        if not self.llm or not self.llm.available():
            raise LLMError("综合练习生成需要文本模型。")
        scenario = scenario or scenario_for(self.settings)
        if not scenario.uses_learner:
            learner = {}
            style_context = ""
        prompt = exercise_synthesis_user_prompt(
            video_title=video_title,
            material=material,
            learner=learner,
            style_context=style_context,
        )
        synth_kind = getattr(getattr(scenario, "closing", None), "synthesize_kind", "")
        system_prompt = (
            GENERAL_EXERCISE_SYNTH_SYSTEM
            if synth_kind == "general_exercise"
            else COURSE_EXERCISE_SYNTH_SYSTEM
        )
        text = self._chat(
            system_prompt,
            {"role": "user", "content": prompt},
            used_images=0,
            max_tokens=int(self.settings.teacher_max_tokens),
            temperature=0.3,
        )
        text = (text or "").strip()
        # Models sometimes wrap a markdown document in a single outer fence.
        text = re.sub(r"^```(?:markdown|md)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        return text.strip()

    def grade_exercise(
        self,
        *,
        question: str,
        code: str,
        exec_status: str,
        stdout: str = "",
        stderr: str = "",
        expected_output: str = "",
        language: str = "go",
        reference_answer: str = "",
    ) -> str:
        """Return the raw grading JSON for one submission.

        Parsing lives in :mod:`practice` so the model contract can be tested
        without an LLM; this method only performs the call.
        """
        if not self.llm or not self.llm.available():
            raise LLMError("练习批改需要文本模型。")
        if language.strip().lower() == "text":
            system = OPEN_EXERCISE_GRADE_SYSTEM
            prompt = open_exercise_grade_user_prompt(
                question=question,
                answer=code,
                reference_answer=reference_answer or expected_output,
            )
        else:
            system = EXERCISE_GRADE_SYSTEM
            prompt = exercise_grade_user_prompt(
                question=question,
                code=code,
                exec_status=exec_status,
                stdout=stdout,
                stderr=stderr,
                expected_output=expected_output,
            )
        max_tokens = min(GRADE_MAX_TOKENS_CAP, int(self.settings.teacher_max_tokens))
        return self._chat(
            system,
            {"role": "user", "content": prompt},
            used_images=0,
            max_tokens=max_tokens,
            temperature=0.1,
            timeout=GRADE_TIMEOUT,
            retries=0,
        )


def normalize_teacher_markdown(text: str, section: SectionSpec, approved_frames: list[dict[str, Any]]) -> tuple[str, str]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:markdown|md)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    # Remove images that were not supplied by the reviewer. This is a prompt-injection and hallucination guard.
    allowed = {str(f.get("markdown_path", "")) for f in approved_frames if f.get("markdown_path")}

    def repl(match: re.Match[str]) -> str:
        path = match.group(1).strip()
        return match.group(0) if path in allowed else ""

    # Fail closed: if no frames were approved, remove every image the model tried to add.
    text = re.sub(r"!\[[^\]]*\]\(([^)]+)\)", repl, text)
    first_heading = re.search(r"^##\s+(.+)$", text, flags=re.M)
    stamp = format_timestamp(section.start)
    if first_heading:
        heading = first_heading.group(1).strip()
        title = re.sub(r"\s*\[[0-9:]{4,8}\]\s*$", "", heading).strip()
        if not re.search(r"\[[0-9:]{4,8}\]", heading):
            text = text[: first_heading.start(1)] + f"{heading}        [{stamp}]" + text[first_heading.end(1) :]
    else:
        title = section.title_hint.strip() or f"第 {section.index} 节"
        text = f"## {title}        [{stamp}]\n\n{text}"
    title = title or section.title_hint or f"第 {section.index} 节"
    text = text.strip() + "\n"
    return text, title


def normalize_compact_note(text: str, video_title: str, approved_frames: list[dict[str, Any]]) -> tuple[str, str]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:markdown|md)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    allowed = {str(f.get("markdown_path", "")) for f in approved_frames if f.get("markdown_path")}

    def image_repl(match: re.Match[str]) -> str:
        path = match.group(1).strip()
        return match.group(0) if path in allowed else ""

    text = re.sub(r"!\[.*?\]\(([^)\n]+)\)", image_repl, text)
    # Section headings are the structure now: one '##' per technique. The old
    # contract downgraded them to bold labels, which is what produced walls of
    # text with no visible order.
    headings = list(re.finditer(r"^#\s+(.+?)\s*$", text, flags=re.M))
    topic = short_course_title(video_title)
    # A numbered lecture has one correct H1: "15.结构体". Do not let the model
    # reintroduce the playlist style heading after the prompt has been fixed.
    numbered_topic = bool(re.match(r"^\d+[.、]\s*\S+", topic or ""))
    if not headings:
        title = topic
        text = f"# {title}\n\n{text}"
    else:
        title = headings[0].group(1).strip()
        if numbered_topic:
            title = topic
        elif title in {"这节课在讲什么", "本课", "课堂笔记"} or title.startswith("这节课在讲什么"):
            title = topic
        else:
            title = re.sub(r"\s*课堂笔记\s*$", "", title).strip() or topic
        text = text[: headings[0].start(1)] + title + text[headings[0].end(1) :]
        # Remove any extra H1 blocks, keeping their body.
        extra = list(re.finditer(r"^#\s+.+?\s*$", text, flags=re.M))[1:]
        for match in reversed(extra):
            text = text[: match.start()] + text[match.end() :]
    text = re.sub(r"^\s*目录\s*$\n?", "", text, flags=re.M)
    return text.strip() + "\n", title
