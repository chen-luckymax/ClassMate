"""Adaptive tutor v1: FTS5 anchors -> learner slice -> scaffold -> citation check -> evidence."""

from __future__ import annotations

import hashlib
import logging
import math
import re
import sqlite3
import uuid
from typing import Any, Callable
from ..core import Database, SchemaVersionError, StorageError, ValidationError, append_event, now_iso
from ..core.migrations import LATEST_VERSION
from ..learner import LearnerRepository
from ..utils import format_timestamp, truncate_text
from .anchors import (
    _clean_media_id,
    _like_terms,
    has_meaningful_query,
    search_anchors,
    sync_media_cues,
    window_anchor,
)
from .focus_flow import (
    FOCUS_KINDS,
    LEVELS,
    STRATEGY_KEYS,
    VERDICTS,
    normalize_focus_context,
    over_limit,
    preference_update_for_verdict,
    trim_to_contract,
)
from .focus_fallback import fallback_answer
from .note_context import resolve_note_context, strip_followup_commands
from .prompting import (
    CONTROL_RE,
    INJECTION_REFUSAL,
    QUESTION_INJECTION_RE,
    build_llm_generator,
    build_prompt,
    clean_history as _clean_history,
    default_output_guard,
    sanitize_evidence_text as _sanitize_evidence_text,
)

LOGGER = logging.getLogger(__name__)

_MAX_ANSWER = 8000

_STRICT_LENGTH_SUFFIX: dict[str, str] = {
    "L1": "\n补充硬性长度要求：回答不超过 80 字、最多 2 句，只保留结论和最直接依据；超出即不合格，请删到上限以内。",
    "L2": "\n补充硬性长度要求：回答不超过 180 字；超出即不合格，请删到上限以内。",
    "L3": "\n补充硬性长度要求：回答不超过 360 字；超出即不合格，请删到上限以内。",
    "L4": "\n补充硬性长度要求：回答不超过 700 字；超出即不合格，请删到上限以内。",
}


def _clean(value: Any, name: str, limit: int, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{name} 必须是字符串")
    text = value.strip()
    if required and not text:
        raise ValidationError(f"{name} 不能为空")
    if len(text) > limit:
        raise ValidationError(f"{name} 太长（最多 {limit} 字）")
    if CONTROL_RE.search(text):
        raise ValidationError(f"{name} 含非法控制字符")
    return text


def _finite_playhead(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValidationError("playhead 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError("playhead 必须是数字") from exc
    if not math.isfinite(number) or number < 0 or number > 1e7:
        raise ValidationError("playhead 超出范围")
    return number




def _dedupe_anchors(anchors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for anchor in anchors:
        key = (round(float(anchor["start"]), 2), round(float(anchor["end"]), 2), str(anchor["text"])[:80])
        if key in seen:
            continue
        seen.add(key)
        out.append(anchor)
    return out


class TutorService:
    """Deterministic tutor v1 with optional injected LLM generator."""

    def __init__(
        self,
        db: Database,
        settings: Any = None,
        *,
        generator: Callable[[str], str] | None = None,
        output_guard: Callable[[str, list[dict[str, Any]]], bool] | None = None,
    ):
        self.db = db
        self.settings = settings
        self.generator = generator
        self.output_guard = output_guard or default_output_guard

    def _collect_anchors(
        self,
        question: str,
        *,
        media_id: str,
        playhead: float | None,
        concept: str,
        top_k: int,
        focus_text: str = "",
    ) -> tuple[list[dict[str, Any]], bool]:
        if not media_id:
            return [], False
        if self.settings is not None:
            try:
                sync_media_cues(self.settings, self.db, media_id)
            except Exception:
                pass
        current = None
        if playhead is not None:
            try:
                current = window_anchor(self.db, media_id, playhead)
            except ValidationError:
                current = None
        # Follow-up command phrases ("请用一句话直答", "举个例子", "换个说法",
        # "考考我", "为什么"...) shape the answer but do not name the topic.
        # They must not be fed to subtitle FTS as the search subject; the topic
        # comes from focus_text / focus_context / the current section instead.
        subject = strip_followup_commands(question)
        query = subject if len(subject) >= 2 else (concept or question)
        meaningful = has_meaningful_query(subject)
        if concept and not meaningful:
            # Only vague contextual asks ("这一段没懂") may lean on the current
            # concept. A concrete off-topic question must not become grounded
            # just because the UI attached the concept being studied.
            if concept not in query:
                query = f"{query} {concept}"
        found: list[dict[str, Any]] = []
        if meaningful or concept:
            try:
                found = search_anchors(self.db, media_id, query, limit=top_k)
            except ValidationError:
                found = []
        anchors: list[dict[str, Any]] = []
        if found:
            if current is not None:
                anchors.append(current)
            anchors.extend(found)
        elif current is not None and (not meaningful or focus_text):
            # Vague contextual asks ("这一段没听懂") or pointed questions may use
            # the playhead window; an off-topic question must stay ungrounded.
            anchors.append(current)
        if focus_text and current is not None and not any(a is current for a in anchors):
            anchors.insert(0, current)
        merged = _dedupe_anchors(anchors)
        return merged[: max(1, top_k + (1 if playhead is not None else 0))], bool(found)

    def _scaffold(
        self,
        question: str,
        anchors: list[dict[str, Any]],
        slice_data: dict[str, Any],
        concept: str,
        *,
        note_context: str = "",
        note_section: str = "",
    ) -> str:
        if not anchors:
            safe_question = _sanitize_evidence_text(truncate_text(question, 80))
            if note_context.strip():
                return (
                    "字幕里没直接对上你问的这句；先看这节笔记："
                    f"{truncate_text(note_context, 240)}。"
                    "可以围绕笔记再问一次，课程没讲到的部分不要当作课程原话。"
                )
            return (
                f"我在当前课程的字幕和笔记里没找到和「{safe_question}」直接相关的内容。"
                "这段没讲，我不能装懂；你可以点开原视频对应位置核对，或换一个更具体的说法再问我。"
            )
        first = anchors[0]
        lines = [
            "先给结论：",
            f"按原文这一段，先抓住这句：[{first['timecode']}] "
            f"{truncate_text(_sanitize_evidence_text(first['text']), 180)}",
        ]
        prereqs = slice_data.get("prerequisites") or []
        if prereqs:
            known = [
                _sanitize_evidence_text(str(p.get("from_concept")))
                for p in prereqs[:2]
                if p.get("from_concept") and (p.get("status") == "learned" or float(p.get("mastery") or 0) >= 0.6)
            ]
            missing = [
                _sanitize_evidence_text(str(p.get("from_concept")))
                for p in prereqs[:2]
                if p.get("from_concept") and str(p.get("from_concept")) not in known
            ]
            if known:
                lines.append(f"搭桥：你之前已经接触过 {'、'.join(f'「{n}」' for n in known)}，可以把它和现在这段放在一起理解。")
            if missing:
                lines.append(f"搭桥：先补一下前置 {'、'.join(f'「{n}」' for n in missing)}，再听这一段会顺很多。")
        misconceptions = slice_data.get("misconceptions") or []
        if misconceptions:
            mis = misconceptions[0]
            lines.append(
                f"先接上你上次的卡点：{truncate_text(_sanitize_evidence_text(str(mis.get('text') or '')), 120)}"
                + (f"（例子：{truncate_text(_sanitize_evidence_text(str(mis.get('trigger_example') or '')), 100)}）" if mis.get("trigger_example") else "")
                + "。这次换个角度，先对照原文再往下推。"
            )
        prefs = slice_data.get("preferences") or {}
        example_type = prefs.get("example_type")
        if isinstance(example_type, str) and example_type.strip():
            clean_pref = truncate_text(_sanitize_evidence_text(" ".join(example_type.split())), 40)
            lines.append(f"例子偏好：你更喜欢「{clean_pref}」类的例子，下面就用这个方向来想。")
        if concept:
            lines.append(f"这段对应的概念是「{_sanitize_evidence_text(concept)}」。")
        lines.append("回到原文证据：")
        for anchor in anchors[:3]:
            start = format_timestamp(float(anchor["start"]))
            end = format_timestamp(float(anchor["end"]))
            lines.append(
                f"- [{anchor['timecode']}]（{start}–{end}）"
                f"{truncate_text(_sanitize_evidence_text(str(anchor['text'])), 220)}"
            )
        lines.append("检查一下：合上原文，你会怎么用自己的话复述这一段在解释什么？")
        return "\n".join(lines)

    def _focus_fallback_answer(
        self,
        question: str,
        focus_text: str,
        slice_data: dict[str, Any],
        concept: str,
        level: str = "",
    ) -> str:
        """Readable fallback for a pointed-at snippet with no matching cue.

        Delegates to the pure :mod:`focus_fallback` module: it explains the
        visible line (comment, names, statement kind, condition) and flags
        missing context instead of reciting a methodology lecture. Length
        enforcement against the level contract happens in :meth:`explain`.
        """
        prefs = slice_data.get("preferences") or {}
        return fallback_answer(
            question, focus_text, concept=concept, preferences=prefs, level=level,
        )

    def _note_fallback_answer(self, note_section: str, note_context: str, question: str = "") -> str:
        """Honest, short degradation message when the model is unavailable.

        It must NOT dump the note body: when the model fails a learner asking
        about one sentence used to receive a screenful of unrelated section
        text and assumed the pet was "only reciting notes".
        """
        title = f"「{note_section}」" if note_section.strip() else "这一节"
        asked = f"你问的「{truncate_text(question, 28)}」" if str(question or "").strip() else "这个问题"
        return (
            f"刚才讲解模型暂时没能回答，{asked}我没答上来。"
            f"{title}的笔记还在，稍后再问一次，或者把具体不懂的那句圈出来问我。"
        )

    @staticmethod
    def _cited_anchors(answer: str, anchors: list[dict[str, Any]]) -> list[dict[str, Any]]:
        text = str(answer or "")
        matched = []
        for anchor in anchors:
            code = str(anchor.get("timecode") or "")
            if not code:
                continue
            pattern = r"(?<![0-9:])" + re.escape(code) + r"(?![0-9:])"
            if re.search(pattern, text):
                matched.append(anchor)
        return matched

    @staticmethod
    def _answer_overlaps_evidence(answer: str, anchors: list[dict[str, Any]]) -> bool:
        """Require at least one informative term shared with cited cues."""
        answer_terms = set(_like_terms(answer))
        if not answer_terms:
            return False
        for anchor in anchors:
            if answer_terms & set(_like_terms(str(anchor.get("text") or ""))):
                return True
        return False

    def _prepare_explain_inputs(
        self,
        question: str,
        *,
        media_id: str,
        playhead: float | None,
        concept: str,
        top_k: int,
        focus_text: str,
        focus_context: dict[str, Any] | None,
        level: str,
        strategy: str,
        source_kind: str,
    ) -> dict[str, Any]:
        """Validate request fields and resolve focus/note context."""
        question = _clean(question, "question", 2000, required=True)
        media_id = _clean(media_id, "media_id", 160)
        if media_id:
            media_id = _clean_media_id(media_id)
        concept = _clean(concept, "concept", 80)
        focus_text = _clean(focus_text, "focus_text", 2000)
        playhead = _finite_playhead(playhead)
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 8:
            raise ValidationError("top_k 必须是 1 到 8 的整数")
        if level and level not in LEVELS:
            raise ValidationError("level 必须是 L1 到 L4 之一")
        if strategy and strategy not in STRATEGY_KEYS:
            raise ValidationError("strategy 不合法")
        if source_kind and source_kind not in FOCUS_KINDS:
            raise ValidationError("source_kind 不合法")

        ctx: dict[str, Any] | None = None
        section_extras: dict[str, Any] = {}
        if focus_context is not None:
            if not isinstance(focus_context, dict):
                raise ValidationError("focus_context 必须是对象")
            for key in ("section_id", "section_title", "section_start", "section_end"):
                section_extras[key] = focus_context.get(key)
            ctx = normalize_focus_context(
                focus_context.get("kind", "text"),
                focus_context.get("content", ""),
                timecode=focus_context.get("timecode", ""),
                section=focus_context.get("section", ""),
                before_after=focus_context.get("before_after"),
            )
        eff_focus_text = (ctx["content"] if ctx and ctx["content"] else focus_text)
        note = resolve_note_context(
            self.settings,
            media_id=media_id,
            playhead=playhead,
            focus_context={**section_extras, **(ctx or {})},
        )
        return {
            "question": question,
            "media_id": media_id,
            "concept": concept,
            "playhead": playhead,
            "ctx": ctx,
            "eff_focus_text": eff_focus_text,
            "note_context": note["note_context"],
            "note_section": note["section_title"],
        }

    def _fallback_explain_answer(
        self,
        question: str,
        anchors: list[dict[str, Any]],
        slice_data: dict[str, Any],
        concept: str,
        *,
        eff_focus_text: str,
        note_context: str,
        note_section: str,
        level: str,
    ) -> tuple[str, bool]:
        has_focus = bool(eff_focus_text)
        has_note = bool(note_context)
        if has_focus:
            answer = self._focus_fallback_answer(
                question, eff_focus_text, slice_data, concept, level,
            )
            return answer, True
        if has_note:
            return self._note_fallback_answer(note_section, note_context, question), True
        answer = self._scaffold(
            question, anchors, slice_data, concept,
            note_context=note_context, note_section=note_section,
        )
        return answer, True

    def _model_answer(
        self,
        prompt: str,
        anchors: list[dict[str, Any]],
        *,
        has_focus: bool,
        has_note: bool,
        level: str,
    ) -> tuple[str, bool, list[dict[str, Any]], bool]:
        """Call the generator and enforce length/guard rules.

        Returns ``(candidate, trimmed, matched, failed)``. A non-empty
        ``candidate`` means the model path succeeded; otherwise the caller
        applies the deterministic fallback.
        """
        trimmed = False
        try:
            candidate = str(self.generator(prompt) or "").strip()
            if over_limit(candidate, level, _MAX_ANSWER):
                retry_suffix = _STRICT_LENGTH_SUFFIX.get(level, "")
                if retry_suffix:
                    candidate = str(self.generator(prompt + retry_suffix) or "").strip()
            if not candidate:
                raise ValueError("模型回答为空")
            if level:
                candidate, trimmed = trim_to_contract(candidate, level)
            elif len(candidate) > _MAX_ANSWER:
                raise ValueError("模型回答过长")
            matched = self._cited_anchors(candidate, anchors)
            guard_anchors = matched or anchors
            if has_focus or has_note:
                # Focus / note-grounded: timecodes are optional. The guard only
                # trips echoed prompt-injection payloads.
                guard_ok = bool(self.output_guard(candidate, guard_anchors))
            else:
                if not matched:
                    raise ValueError("模型回答缺少可核对的时间码引用")
                if not self._answer_overlaps_evidence(candidate, matched):
                    raise ValueError("模型回答与所引字幕没有可核对的内容重合")
                guard_ok = bool(self.output_guard(candidate, matched))
            if not guard_ok:
                raise ValueError("模型回答未通过输出策略校验")
            return candidate, trimmed, matched, False
        except Exception as exc:
            LOGGER.warning(
                "tutor model answer failed: %s: %s",
                type(exc).__name__,
                str(exc).replace("\n", " ")[:200],
            )
            return "", trimmed, [], True

    def explain(
        self,
        question: str,
        *,
        media_id: str = "",
        playhead: float | None = None,
        concept: str = "",
        top_k: int = 3,
        model_requested: bool = False,
        history: list[dict[str, str]] | None = None,
        focus_text: str = "",
        focus_context: dict[str, Any] | None = None,
        level: str = "",
        strategy: str = "",
        source_kind: str = "",
    ) -> dict[str, Any]:
        p = self._prepare_explain_inputs(
            question,
            media_id=media_id,
            playhead=playhead,
            concept=concept,
            top_k=top_k,
            focus_text=focus_text,
            focus_context=focus_context,
            level=level,
            strategy=strategy,
            source_kind=source_kind,
        )
        question, media_id, concept = p["question"], p["media_id"], p["concept"]
        playhead, ctx = p["playhead"], p["ctx"]
        eff_focus_text = p["eff_focus_text"]
        note_context, note_section = p["note_context"], p["note_section"]

        learner = LearnerRepository(self.db)
        slice_data = learner.get_slice(concept)
        injectable = [question, eff_focus_text]
        if ctx:
            injectable += [ctx["content"], ctx["section"], ctx["timecode"]]
            before_after = ctx["before_after"]
            injectable += list(before_after.get("before") or [])
            injectable += list(before_after.get("after") or [])
        injection = any(
            QUESTION_INJECTION_RE.search(str(text)) for text in injectable if text
        )
        if injection:
            anchors = []
        else:
            anchors, _had_search_hit = self._collect_anchors(
                question, media_id=media_id, playhead=playhead, concept=concept, top_k=top_k,
                focus_text=eff_focus_text,
            )
        degraded = False
        mode = "scaffold"
        citations: list[dict[str, Any]] = []
        trimmed = False
        has_focus = bool(eff_focus_text)
        has_note = bool(note_context)

        if injection:
            answer = INJECTION_REFUSAL
            grounded = False
        elif not anchors and not has_focus and not has_note:
            answer = self._scaffold(
                question, anchors, slice_data, concept,
                note_context=note_context, note_section=note_section,
            )
            grounded = False
        elif self.generator is not None:
            prompt = build_prompt(
                question, anchors, slice_data,
                history=_clean_history(history),
                focus_text=eff_focus_text,
                focus_context=ctx,
                level=level,
                strategy=strategy,
                note_context=note_context,
                note_section=note_section,
            )
            candidate, trimmed, matched, failed = self._model_answer(
                prompt, anchors, has_focus=has_focus, has_note=has_note, level=level,
            )
            if not failed:
                answer, grounded, mode, citations = candidate, True, "model", matched
            else:
                degraded = True
                answer, grounded = self._fallback_explain_answer(
                    question, anchors, slice_data, concept,
                    eff_focus_text=eff_focus_text,
                    note_context=note_context,
                    note_section=note_section,
                    level=level,
                )
                citations = []
        else:
            degraded = bool(model_requested)
            answer, grounded = self._fallback_explain_answer(
                question, anchors, slice_data, concept,
                eff_focus_text=eff_focus_text,
                note_context=note_context,
                note_section=note_section,
                level=level,
            )
            citations = []

        if level:
            answer, fb_trimmed = trim_to_contract(answer, level)
            trimmed = trimmed or fb_trimmed
        if trimmed:
            LOGGER.warning("tutor answer trimmed to level %s (%d chars)", level or "-", len(answer))
        if not grounded:
            citations = []
        elif not citations and not has_focus and not has_note:
            citations = self._cited_anchors(answer, anchors)
        now = now_iso()
        source_kind_final = source_kind or (ctx["kind"] if ctx else "")
        explanation_id = f"expl_{hashlib.sha1(f'{question}|{media_id}|{now}|{uuid.uuid4().hex}'.encode('utf-8')).hexdigest()[:12]}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO explanations (id, media_id, concept, question, playhead, anchors_json, "
                "answer, citations_json, grounded, mode, created_at, level, verdict, source_kind, "
                "focus_text) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    explanation_id, media_id, concept, question, playhead,
                    _dump(anchors), answer, _dump(citations), int(bool(grounded)), mode, now,
                    level, "", source_kind_final, eff_focus_text[:2000],
                ),
            )
            append_event(
                conn,
                "tutor.explanation_created",
                "explanation",
                explanation_id,
                {
                    "media_id": media_id,
                    "concept": concept,
                    "grounded": bool(grounded),
                    "mode": mode,
                    "citation_count": len(citations),
                    "length_trimmed": bool(trimmed),
                },
                source="tutor",
            )
        return {
            "id": explanation_id,
            "answer": answer,
            "anchors": anchors,
            "citations": citations,
            "concept": concept,
            "grounded": bool(grounded),
            "mode": mode,
            "degraded": degraded,
            "level": level,
            "strategy": strategy,
            "source_kind": source_kind_final,
        }

_EXPLANATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def record_explanation_verdict(
    settings: Any,
    explanation_id: str,
    verdict: str,
    *,
    level: str = "",
    concept: str = "",
    media_id: str = "",
    source_ref: str = "pet:focus",
) -> bool:
    """Persist a learner verdict against an explanation and update learner state.

    Returns ``False`` when the settings/database are unavailable or the
    explanation row does not exist. Signal and preference writes are best
    effort: they do not roll back an already-recorded verdict.
    """
    if verdict not in VERDICTS:
        raise ValidationError("verdict 必须是 understood 或 not_yet")
    explanation_id = str(explanation_id or "").strip()
    if not _EXPLANATION_ID_RE.fullmatch(explanation_id):
        raise ValidationError("explanation_id 不合法")
    if level and level not in LEVELS:
        raise ValidationError("level 必须是 L1 到 L4 之一")
    concept = _clean(concept, "concept", 80)
    media_id = _clean(media_id, "media_id", 160)

    data_dir = getattr(settings, "data_dir", None)
    if not data_dir:
        return False
    db = Database.from_settings(settings)
    if not db.path.is_file():
        return False
    try:
        if db.version() < LATEST_VERSION:
            return False
    except (sqlite3.Error, OSError, SchemaVersionError, StorageError):
        return False

    try:
        with db.transaction() as conn:
            cur = conn.execute(
                "UPDATE explanations SET verdict = ? WHERE id = ?",
                (verdict, explanation_id),
            )
            if cur.rowcount == 0:
                return False
    except (sqlite3.Error, OSError, ValidationError, StorageError, SchemaVersionError):
        return False

    if concept:
        try:
            repo = LearnerRepository(db)
            signal = "just_right" if verdict == "understood" else "not_understood"
            detail: dict[str, Any] = {"explanation_id": explanation_id}
            if level:
                detail["level"] = level
            repo.record_signal(
                concept, signal, source_ref=source_ref, media_id=media_id, detail=detail,
            )
        except Exception:
            pass

    try:
        repo = LearnerRepository(db)
        for key, value in preference_update_for_verdict(level, verdict).items():
            repo.set_preference(key, value)
    except Exception:
        pass

    return True


def _dump(value: Any) -> str:
    import json

    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValidationError("讲解数据不是合法 JSON") from exc