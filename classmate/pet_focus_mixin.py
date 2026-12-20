"""Focus ladder, intent routing and action-confirm handlers for the pet.

This module is a plain mixin (not a ``QObject``): it holds the controller
methods that drive the L1–L4 focus ladder, the meta / action / chat shortcut
routing, and the pending-action confirm / cancel flow. ``PetController`` inherits
this mixin first so its methods resolve before Qt's base class.

Required host members (provided by ``PetController``)
-----------------------------------------------------
State attributes:
    settings, run, t, _live, _match_source, focus, _focus_generation,
    pending_focus, focus_flow, pending_action,
    last_feedback, feedback_recorded.

Helpers / signals:
    ask(question, *, focus_text, display_text, focus_context, level, strategy,
        source_kind) -> bool,
    _append_chat(run_id, message),
    _set_status(text), _set_state(state, *, hold_ms), _write_state(),
    start_focus(kind, minutes=None), stop_focus(), open_site(), set_dnd(enabled),
    focusUiChanged, conversationChanged, answerReady, _focusOcrReady.

The mixin never instantiates Qt objects; it only calls host helpers and emits
host signals exactly as the controller used to.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

from . import chat_reply, desktop_theme, note_sections, pet_action_policy, pet_affect, segment_help
import logging

from .utils import format_timestamp, read_json

LOGGER = logging.getLogger(__name__)

_SENTENCE_END = re.compile(r"[。！？!?；;]")
_TIME_LINK = re.compile(r"\[\d{1,2}:\d{2}(?::\d{2})?\]")
_FENCE_LINE = re.compile(r"^\s*(```|~~~)")
_IMAGE_LINE = re.compile(r"!\[[^\]]*\]\([^)]*\)")


class PetFocusMixin:
    """Shared focus-ladder / intent-handler behaviour for the pet controller."""

    # -- focus ladder / action confirm ---------------------------------

    def focus_action(self, action: str) -> bool:
        """Drive the L1–L4 ladder for the active focus flow."""
        allowed, status = pet_action_policy.focus_action_guard(self.focus_flow, self.run, self.busy)
        if not allowed:
            self._set_status(status)
            return False
        from .tutor import focus_flow

        flow = self.focus_flow
        level = str(flow.get("level") or "L1")
        ctx = flow.get("context") or {}

        if action == "enough":
            return self._finish_focus_enough(flow)

        result = focus_flow.level_action_result(level, action)
        if result is None:
            self._set_status("这一步现在不能点。")
            return False
        next_level = str(result.get("next_level") or level)
        misses = int(flow.get("misses", 0))
        if misses >= 2:
            next_level = focus_flow.escalate_after_miss(level, misses)
        questions = {
            "simplify": "还是有点绕，请换个更通俗的说法再讲一遍，短一点。",
            "example": "请给一个最小、能照着做/照着敲的例子。",
            "upgrade": "请把这一小段完整讲一遍：分步推导 + 例子 + 常见误区。",
        }
        question = questions.get(action)
        if not question:
            self._set_status("这一步现在不能点。")
            return False
        content = str(ctx.get("content") or "")
        display_text = f"【指这里·{next_level}】{desktop_theme.brief(content, 36)}"
        started = self.ask(
            question,
            focus_text=content,
            display_text=display_text,
            focus_context=ctx,
            level=next_level,
            strategy=str(flow.get("strategy") or ""),
            source_kind=str(flow.get("source_kind") or ""),
        )
        if started:
            flow["level"] = next_level
            flow["misses"] = 0
        return started

    def _finish_focus_enough(self, flow: dict[str, Any]) -> bool:
        explanation_id = str(flow.get("explanation_id") or "")
        concept = str(flow.get("concept") or "")
        media_id = str(flow.get("media_id") or "")
        recorded = False
        record_note = ""
        if explanation_id:
            try:
                from . import tutor

                recorded = bool(
                    tutor.record_explanation_verdict(
                        self.settings,
                        explanation_id,
                        "understood",
                        level=str(flow.get("level") or ""),
                        concept=concept,
                        media_id=media_id,
                    )
                )
            except Exception as exc:
                record_note = f"（这条掌握度没记上：{desktop_theme.brief(str(exc), 60)}）"
        self.focus_flow = None
        if concept:
            self.last_feedback = {
                "concept": concept,
                "explanation_id": explanation_id,
                "media_id": media_id,
            }
        else:
            self.last_feedback = None
        self.feedback_recorded = "just_right"
        self._append_chat(
            str(self.run["run_id"] or ""),
            {"role": "assistant", "content": "好，那这一小段先到这儿 ✅", "source": "依据课程"},
        )
        self.focusUiChanged.emit()
        self.conversationChanged.emit()
        if recorded or not explanation_id:
            self._set_status("已记下：这一段懂了。" + record_note)
        else:
            self._set_status("这一段先到这儿。" + record_note)
        self._write_state()
        return True

    # -- focus request lifecycle (loading / cancel / late-result drop) ----

    def cancel_focus(self) -> bool:
        """Drop a pending focus request and invalidate any in-flight OCR result.

        Returns True when there was a pending focus to clear. After the
        generation bump, a stale worker result is ignored instead of repainting
        an old panel. The saved screenshot preview is released on cancel.
        """
        had = self.pending_focus is not None
        self._focus_generation += 1
        self._release_pending_preview()
        self.pending_focus = None
        self.focusUiChanged.emit()
        return had

    def _release_pending_preview(self) -> None:
        """Delete the saved screenshot preview tied to the pending focus, if any.

        The OCR worker must not unlink the preview: the panel keeps showing it
        until the request is cancelled, re-picked, or submitted. Missing files
        and cleanup errors are tolerated so a cleanup failure never breaks focus.
        """
        pending = self.pending_focus
        if not isinstance(pending, dict):
            return
        preview = str(pending.get("preview_path") or "")
        if not preview:
            return
        pending["preview_path"] = ""
        try:
            Path(preview).unlink(missing_ok=True)
        except OSError:
            LOGGER.debug("release preview failed: %s", preview, exc_info=True)

    def begin_focus_loading(self, kind: str) -> int:
        """Enter the loading state for a focus request; return its generation token."""
        self._focus_generation += 1
        self._release_pending_preview()
        token = self._focus_generation
        self.pending_focus = {
            "run_id": str(self.run["run_id"] or "") if self.run else "",
            "status": "loading",
            "source_kind": str(kind or ""),
            "focus_error": "",
            "loading_text": "正在识别… 请稍等",
            "context": {},
            "source_label": "",
            "preview_path": "",
        }
        self.focusUiChanged.emit()
        return token

    def finish_focus_ocr(self, text: str, error: str = "", token: int | None = None) -> None:
        """Called from the OCR worker thread; delivered on the UI thread.

        A ``token`` from :meth:`begin_focus_loading` lets the UI thread drop a
        late result after a cancel or a superseding request.
        """
        self._focusOcrReady.emit(str(text or ""), str(error or ""), token)

    def _on_focus_ocr(self, text: str, error: str, token: object = None) -> None:
        if token is not None and token != self._focus_generation:
            # Cancelled / superseded: a late OCR result must not bring back an
            # old panel or overwrite the current pending state.
            return
        if not self.run:
            self._set_status("先点「打开网页」导入或生成一节课，再指哪问。")
            return
        snippet = " ".join(str(text or "").split())
        if error or len(snippet) < 2:
            message = str(error or "").strip() or "没看清框里的字，框紧一点再试一次"
            self._pending_focus_error(message)
            return
        source_kind = self._pending_source_kind()
        self.present_focus(text, source_kind=source_kind)

    def _pending_source_kind(self) -> str:
        """Map the picker mode recorded in pending_focus to a stored source_kind."""
        raw = str((self.pending_focus or {}).get("source_kind") or "")
        return {"text": "area_text", "region": "screen"}.get(raw, raw or "screen")

    def auto_focus_current(self) -> bool:
        """Present the current content as a ready focus, no OCR call.

        Prefer the AI note for the section under the playhead; only fall back to
        the subtitle window when there is no section or no usable note sentence.
        A final fallback reads the first usable note paragraph. If nothing usable
        exists, an error state with a plain-language hint is recorded and False
        is returned.
        """
        self._focus_generation += 1
        snippet = self._current_note_section_snippet()
        if snippet is None:
            snippet = self._current_subtitle_snippet()
        if snippet is None:
            snippet = self._note_paragraph_snippet()
        if snippet is None:
            self._pending_focus_error("当前还没有可识别的字幕或笔记内容，先点开一节课再试。")
            return False
        ok = self.present_focus(
            snippet["text"],
            kind=snippet["kind"],
            source_kind="auto",
            timecode=snippet["timecode"],
            section=snippet["section"],
            before_after=snippet["before_after"],
            source_label=snippet["source_label"],
        )
        return bool(ok)

    # -- current-content resolution ----------------------------------------

    def _current_note_section_snippet(self) -> dict[str, Any] | None:
        """Resolve the playhead section and its cleanest note sentence.

        Sections come from ``note.md`` through :func:`note_sections.build_sections`
        aligned to transcript cues. The returned ``text`` is a note sentence, not
        the ASR subtitle line.
        """
        if not self.run:
            return None
        work_dir = str(self.run["work_dir"])
        try:
            from . import tutor

            markdown = tutor.note_markdown(work_dir)
        except Exception:
            markdown = ""
        if not markdown.strip():
            return None

        cues: list[dict[str, Any]] = []
        try:
            window = segment_help.segment_window(work_dir, self.t)
            if window.get("ok"):
                cues = [cue for cue in window.get("cues") or [] if isinstance(cue, dict)]
        except Exception:
            cues = []

        timeline = read_json(Path(work_dir) / "timeline.json", {}) or {}
        duration = float(timeline.get("duration") or 0.0)
        timeline_sections = timeline.get("sections") if isinstance(timeline, dict) else None
        try:
            sections = note_sections.build_sections(
                markdown,
                cues,
                duration=duration,
                timeline_sections=timeline_sections if isinstance(timeline_sections, list) else None,
            )
        except Exception:
            return None
        section = self._section_at(sections, self.t)
        if section is None:
            return None

        sentence = self._clean_note_sentence(str(section.get("summary") or ""))
        if not sentence:
            sentence = self._clean_note_sentence(str(section.get("markdown") or ""))
        if not sentence:
            return None

        start = float(section.get("start") or 0.0)
        end = float(section.get("end") or start)
        title = str(section.get("title") or "").strip()
        index = section.get("index")
        if not isinstance(index, int) or index <= 0:
            match = re.search(r"(\d+)", str(section.get("id") or ""))
            index = int(match.group(1)) if match else 0
        index_label = f"第 {index} 节" if index > 0 else "本节"
        source_label = f"来自：{index_label} · {title}（{format_timestamp(start)}–{format_timestamp(end)}）"
        return {
            "text": sentence,
            "kind": "note",
            "timecode": format_timestamp(start),
            "section": title,
            "before_after": {"before": [], "after": []},
            "source_label": source_label,
        }

    @staticmethod
    def _section_at(sections: list[dict[str, Any]], t: float) -> dict[str, Any] | None:
        """Pick the section covering ``t``; fall back to the nearest by start."""
        if not sections:
            return None
        inside: dict[str, Any] | None = None
        for section in sections:
            try:
                start = float(section.get("start", 0) or 0.0)
                end = float(section.get("end", 0) or start)
            except (TypeError, ValueError):
                continue
            if start <= t <= end:
                inside = section
                break
        if inside is not None:
            return inside
        return min(sections, key=lambda s: abs(float(s.get("start", 0) or 0.0) - t))

    @staticmethod
    def _clean_note_sentence(markdown: str) -> str:
        """Pull the first usable note sentence out of section markdown.

        Code fences, images and headings are skipped; code backticks and cue
        time links are stripped; the result is one short clean sentence.
        """
        in_fence = False
        for raw_line in str(markdown).splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if _FENCE_LINE.match(line):
                in_fence = not in_fence
                continue
            if in_fence or line.startswith("#"):
                continue
            line = _IMAGE_LINE.sub("", line)
            line = line.replace("`", "")
            line = _TIME_LINK.sub("", line).strip()
            if not line:
                continue
            parts = _SENTENCE_END.split(line, maxsplit=1)
            sentence = parts[0].strip(" ，,、")
            if len(sentence) >= 2:
                return sentence[:120]
        return ""

    def _current_subtitle_snippet(self) -> dict[str, Any] | None:
        """Read the current subtitle/cue window around the playhead (fallback)."""
        if not self.run:
            return None
        try:
            window = segment_help.segment_window(self.run["work_dir"], self.t)
        except Exception:
            return None
        if not window.get("ok"):
            return None
        text = str(window.get("text") or "").strip()
        if len(text) < 2:
            return None
        cues = window.get("cues") or []
        before: list[str] = []
        after: list[str] = []
        if isinstance(cues, list) and cues:
            current_idx = -1
            for idx, cue in enumerate(cues):
                if not isinstance(cue, dict):
                    continue
                try:
                    if float(cue.get("start", 0)) <= self.t <= float(cue.get("end", 0) or cue.get("start", 0)):
                        current_idx = idx
                        break
                except (TypeError, ValueError):
                    continue
            if current_idx >= 0:
                before = [str(cues[i].get("text", "")).strip() for i in range(max(0, current_idx - 2), current_idx)]
                after = [
                    str(cues[i].get("text", "")).strip()
                    for i in range(current_idx + 1, min(len(cues), current_idx + 3))
                ]
        start = window.get("start", self.t)
        timecode = format_timestamp(float(start)) if start is not None else format_timestamp(self.t)
        return {
            "text": text,
            "kind": "video",
            "timecode": timecode,
            "section": str(window.get("title") or ""),
            "before_after": {"before": before, "after": after},
            "source_label": f"来自：字幕 {timecode} 附近",
        }

    def _note_paragraph_snippet(self) -> dict[str, Any] | None:
        """First usable non-heading line of the current note, if any."""
        if not self.run:
            return None
        from . import tutor

        try:
            note_text = tutor.note_markdown(self.run["work_dir"])
        except Exception:
            note_text = ""
        for line in str(note_text).splitlines():
            line = line.strip()
            if line and not line.startswith("#") and len(line) >= 2:
                return {
                    "text": line,
                    "kind": "note",
                    "timecode": "",
                    "section": "",
                    "before_after": {"before": [], "after": []},
                    "source_label": "来自：当前笔记",
                }
        return None

    def focus_ui_state(self) -> dict[str, Any]:
        pending: dict[str, Any] | None = None
        if self.pending_focus:
            ctx = self.pending_focus.get("context") or {}
            from .tutor import focus_flow

            pending = {
                "content": str(ctx.get("content") or ""),
                "kind": str(ctx.get("kind") or ""),
                "section": str(ctx.get("section") or ""),
                "timecode": str(ctx.get("timecode") or ""),
                "status": str(self.pending_focus.get("status") or "ready"),
                "focus_error": str(self.pending_focus.get("focus_error") or ""),
                "loading_text": str(self.pending_focus.get("loading_text") or ""),
                "source_kind": str(self.pending_focus.get("source_kind") or ""),
                "source_label": str(self.pending_focus.get("source_label") or ""),
                "preview_path": str(self.pending_focus.get("preview_path") or ""),
                "options": focus_flow.strategy_options(str(ctx.get("kind") or "text")),
            }
        flow: dict[str, Any] | None = None
        if self.focus_flow:
            from .tutor import focus_flow

            level = str(self.focus_flow.get("level") or "L1")
            flow = {
                "level": level,
                "actions": focus_flow.level_actions(level),
                "strategy": str(self.focus_flow.get("strategy") or ""),
            }
        action: dict[str, Any] | None = None
        if self.pending_action:
            action = {
                "kind": str(self.pending_action.get("kind") or ""),
                "label": str(self.pending_action.get("label") or ""),
                "confirm": str(self.pending_action.get("confirm") or ""),
                "confirm_label": str(self.pending_action.get("confirm_label") or ""),
                "cancel_label": str(self.pending_action.get("cancel_label") or ""),
            }
        return {"pending": pending, "flow": flow, "action": action}

    def _chat_run_key(self) -> str:
        run = getattr(self, "run", None)
        return str(run.get("run_id") or "") if isinstance(run, dict) else ""

    def confirm_action(self) -> bool:
        action = self.pending_action
        if not action:
            self._set_status("现在没有待确认的动作。")
            return False
        kind = str(action.get("kind") or "")
        if kind == "ingest_video":
            url = str(action.get("url") or "")
            title = str(action.get("title") or "新视频")
            self.pending_action = None
            self._ingest_prompt_url = ""
            if url:
                self._start_auto_ingest(url, title, manual=True)
            note = pet_action_policy.confirm_ingest_note(action)
            self._append_chat(
                self._chat_run_key(),
                {"role": "assistant", "content": note, "source": "当前状态"},
            )
            self.focusUiChanged.emit()
            self.conversationChanged.emit()
            self._write_state()
            return True
        note = self._dispatch_action(kind)
        self.pending_action = None
        self._append_chat(
            self._chat_run_key(),
            {"role": "assistant", "content": note, "source": "当前状态"},
        )
        self.focusUiChanged.emit()
        self.conversationChanged.emit()
        self._write_state()
        return True

    def cancel_action(self) -> bool:
        action = self.pending_action
        decision = pet_action_policy.cancel_action_decision(action)
        self.pending_action = None
        if decision.set_cooldown and decision.dismiss_url:
            self._ingest_dismissed_url = decision.dismiss_url
            self._ingest_prompt_url = ""
            self._ingest_cooldown[decision.dismiss_url] = time.monotonic() + 1800.0
            self._set_status(decision.note)
        self._append_chat(
            self._chat_run_key(),
            {"role": "assistant", "content": decision.note, "source": "当前状态"},
        )
        self.focusUiChanged.emit()
        self.conversationChanged.emit()
        self._write_state()
        return decision.had

    def _dispatch_action(self, kind: str) -> str:
        action = self.pending_action or {}
        if kind == "start_focus":
            if action.get("duration_refused") or not pet_action_policy.focus_minutes_in_range(action.get("minutes")):
                return pet_action_policy.DEFAULT_FOCUS_REFUSED_REPLY
            self.start_focus("focus", minutes=int(action["minutes"]))
            return "好的，已开始专注。"
        if kind == "stop_focus":
            if self.focus.active():
                self.stop_focus()
                return "好的，已结束专注。"
            self._set_status("现在没在专注。")
            return "好的，现在没在专注。"
        if kind == "open_site":
            self.open_site()
            return "好的，正在打开网页。"
        if kind == "dnd_on":
            self.set_dnd(True)
            return "好的，已开启勿扰。"
        if kind == "dnd_off":
            self.set_dnd(False)
            return "好的，已关闭勿扰。"
        return pet_action_policy.UNKNOWN_ACTION_REPLY

    def _meta_context(self) -> dict[str, Any]:
        section = ""
        watching = None
        if self.run:
            try:
                from . import segment_help

                window = segment_help.segment_window(self.run["work_dir"], self.t)
                section = str(window.get("title", "") if window.get("ok") else "").strip()
            except Exception:
                section = ""
        else:
            try:
                from .desktop_runs import read_watching

                watching = read_watching(self.settings)
            except Exception:
                watching = None
        context = {
            "has_run": bool(self.run),
            "title": str(self.run.get("title") or self.run.get("run_id") or "") if self.run else "",
            "section": section,
            "time": format_timestamp(self.t),
            "live": self._live,
            "source": self._match_source,
        }
        if watching is not None:
            context["watching"] = watching
            if not self.run:
                context["title"] = watching["title"]
                context["time"] = format_timestamp(watching["current_time"])
                watching["time"] = context["time"]
                context["live"] = bool(watching["playing"]) and watching["fresh"]
        return context

    def _handle_meta(self, question: str, display_text: str = "") -> bool:
        from .tutor import intent

        run = self.run
        run_id = str(run["run_id"] or "") if run else ""
        t = float(self.t)
        shown = str(display_text or "").strip() or question
        self.pending_focus = None
        self.focusUiChanged.emit()
        self._append_chat(run_id, {"role": "user", "content": shown, "t": t})
        answer = intent.meta_answer(self._meta_context())
        self._append_chat(
            run_id,
            {"role": "assistant", "content": answer, "source": intent.source_label("meta")},
        )
        self.last_feedback = None
        self.feedback_recorded = ""
        self._apply_event(["success"], hold_ms=1400)
        self._set_status("小页答好啦")
        self.conversationChanged.emit()
        self.answerReady.emit(
            {"ok": True, "intent": "meta", "source": intent.source_label("meta"), "answer": answer}
        )
        self._write_state()
        return True

    def _handle_action(self, question: str, display_text: str = "") -> bool:
        from .tutor import intent

        run = self.run
        run_id = str(run["run_id"] or "") if run else ""
        t = float(self.t)
        shown = str(display_text or "").strip() or question
        self.pending_focus = None
        self.focusUiChanged.emit()
        action = intent.describe_action(question)
        self._append_chat(run_id, {"role": "user", "content": shown, "t": t})
        decision = pet_action_policy.resolve_action_reply(action)
        if not decision.pending:
            reply = decision.reply
            self._append_chat(
                run_id,
                {"role": "assistant", "content": reply, "source": intent.source_label("action")},
            )
            self.last_feedback = None
            self.feedback_recorded = ""
            self._set_status("这个动作还没接上")
            self._note_affect(pet_affect.FACT_REFUSED)
            self.conversationChanged.emit()
            self.answerReady.emit(
                {"ok": True, "intent": "action", "source": intent.source_label("action"), "answer": reply}
            )
            self._write_state()
            return True
        self.pending_action = action
        self._append_chat(
            run_id,
            {
                "role": "assistant",
                "content": str(action.get("confirm") or ""),
                "source": intent.source_label("action"),
                "pending_action": True,
            },
        )
        self.last_feedback = None
        self.feedback_recorded = ""
        self._set_status("等你说「确认执行」")
        self.focusUiChanged.emit()
        self.conversationChanged.emit()
        self.answerReady.emit(
            {"ok": True, "intent": "action", "source": intent.source_label("action"), "answer": action.get("confirm")}
        )
        self._write_state()
        return True

    def _handle_chat(self, question: str, display_text: str = "") -> bool:
        from .tutor import intent

        run = self.run
        run_id = str(run["run_id"] or "") if run else ""
        t = float(self.t)
        shown = str(display_text or "").strip() or question
        self.pending_focus = None
        self.focusUiChanged.emit()
        self._append_chat(run_id, {"role": "user", "content": shown, "t": t})
        course_title = str(run.get("title") or "") if run else ""
        if not bool(getattr(self.settings, "llm_configured", False)):
            self._finish_chat_reply(
                run_id, chat_reply.fallback_chat_reply(question), intent.source_label("chat"), False
            )
            return True
        # Configured model: answer on a daemon thread and publish back on the
        # controller thread. Do not set busy or touch voice/recording here.
        threading.Thread(
            target=self._chat_reply_worker,
            args=(run_id, question, course_title),
            name="classmate-pet-chat",
            daemon=True,
        ).start()
        return True

    def _chat_reply_worker(self, run_id: str, question: str, course_title: str) -> None:
        result = chat_reply.chat_reply(self.settings, question, course_title=course_title)
        self._chatArrived.emit(run_id, result.reply, result.source, result.from_model)

    def _on_chat_answer(self, run_id: str, reply: str, source: str, from_model: bool) -> None:
        self._finish_chat_reply(run_id, reply, source, from_model)

    def _finish_chat_reply(self, run_id: str, reply: str, source: str, from_model: bool) -> None:
        self._append_chat(run_id, {"role": "assistant", "content": reply, "source": source})
        self.last_feedback = None
        self.feedback_recorded = ""
        self._apply_event(["success"], hold_ms=1200)
        self._note_affect(pet_affect.FACT_CHAT)
        self._set_status("小页陪你聊一句")
        self.conversationChanged.emit()
        self.answerReady.emit(
            {"ok": True, "intent": "chat", "source": source, "answer": reply, "from_model": from_model}
        )
        self._write_state()
