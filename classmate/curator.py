from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .llm import LLMError, OpenAICompatibleClient, vision_user_message
from .models import CurationDecision, FrameCandidate, SubtitleCue
from .prompts import CURATOR_SYSTEM, OCR_CURATOR_SYSTEM, ocr_curator_user_prompt, vlm_curator_user_prompt
from .scanner import extract_retry_frames, subtitle_window
from .utils import atomic_write_json
from .visual import OCRRunner, VisualFeatures, analyze_frame, local_curation


Progress = Callable[[str, float], None]


class Curator:
    def __init__(
        self,
        settings: Settings,
        llm: OpenAICompatibleClient | None,
        ocr: OCRRunner | None = None,
        vision_llm: OpenAICompatibleClient | None = None,
    ):
        self.settings = settings
        self.llm = llm
        self.ocr = ocr or OCRRunner(enabled=settings.enable_ocr)
        # Vision may be a different provider than the text model. Build a dedicated
        # client only when vision is actually configured; otherwise keep None so the
        # fallback path stays explicit.
        if vision_llm is not None:
            self.vision_llm = vision_llm
            self._owns_vision = False
        elif settings.vision_configured:
            self.vision_llm = OpenAICompatibleClient.for_vision(settings)
            self._owns_vision = True
        else:
            self.vision_llm = None
            self._owns_vision = False

    def close(self) -> None:
        if self._owns_vision and self.vision_llm is not None:
            self.vision_llm.close()

    def review_frames(
        self,
        candidates: list[FrameCandidate],
        cues: list[SubtitleCue],
        *,
        video_path: str = "",
        work_dir: str | Path = "",
        progress: Progress | None = None,
    ) -> list[CurationDecision]:
        kept = [c for c in candidates if c.kept]
        retry_budget = max(0, int(len(kept) * self.settings.max_retry_ratio))
        decisions: list[CurationDecision] = []
        total = max(1, len(candidates))
        for index, candidate in enumerate(candidates):
            if progress:
                progress(f"审图 {index + 1}/{total}", index / total)
            if not candidate.kept:
                decisions.append(
                    CurationDecision(
                        frame=Path(candidate.path).name,
                        t=candidate.t,
                        verdict="drop",
                        has_content=False,
                        content_type="none",
                        legible=False,
                        duplicate_of=Path(candidate.duplicate_of).name if candidate.duplicate_of else None,
                        is_face_or_transition=True,
                        reason=f"预筛丢弃：{candidate.prefilter_reason}",
                        caption_hint="",
                        review_mode="prefilter",
                        source_path=candidate.path,
                        sharpness=candidate.sharpness,
                        ocr_text=candidate.ocr_text,
                        ocr_confidence=candidate.ocr_confidence,
                    )
                )
                continue
            try:
                decision, retry_used = self._review_one(candidate, cues, video_path, work_dir, retry_budget)
            except Exception as exc:
                decision = CurationDecision(
                    frame=Path(candidate.path).name,
                    t=candidate.t,
                    verdict="unreviewed",
                    reason=f"审图异常，未阻塞流水线：{type(exc).__name__}: {exc}",
                    review_mode="unreviewed",
                )
                retry_used = 0
            retry_budget -= retry_used
            decisions.append(decision)
        if progress:
            progress("审图完成", 1.0)
        return decisions

    def _review_one(
        self,
        candidate: FrameCandidate,
        cues: list[SubtitleCue],
        video_path: str,
        work_dir: str | Path,
        retry_budget: int,
    ) -> tuple[CurationDecision, int]:
        attempts = 0
        retry_used = 0
        current = candidate
        while True:
            decision = self._review_frame(current, cues)
            decision.attempts = attempts + 1
            decision.source_path = current.path
            decision.sharpness = current.sharpness
            decision.ocr_text = current.ocr_text
            decision.ocr_confidence = current.ocr_confidence
            if decision.verdict != "retry":
                return decision, retry_used
            if attempts >= 2:
                decision.verdict = "drop"
                decision.reason = (decision.reason + "；单帧 retry 达到 2 次上限，最终丢弃").strip("；")
                return decision, retry_used
            if retry_used >= retry_budget:
                decision.verdict = "drop"
                decision.reason = (decision.reason + "；retry 全局轮次预算耗尽，最终丢弃").strip("；")
                return decision, retry_used
            if not video_path:
                decision.verdict = "drop"
                decision.reason = (decision.reason + "；没有可重抽的视频源，最终丢弃").strip("；")
                return decision, retry_used
            attempts += 1
            retry_used += 1
            frames = extract_retry_frames(video_path, current.t, work_dir, self.settings)
            if not frames:
                decision.verdict = "drop"
                decision.reason = "retry 时没有抽到新帧，最终丢弃"
                return decision, retry_used
            current = max(frames, key=lambda f: f.sharpness)

    def _review_frame(self, candidate: FrameCandidate, cues: list[SubtitleCue]) -> CurationDecision:
        features = self._features(candidate)
        candidate.ocr_text = features.ocr_text
        candidate.ocr_confidence = features.ocr_confidence
        candidate.edge_density = features.edge_density
        candidate.face_ratio = features.face_ratio
        candidate.sharpness = features.sharpness or candidate.sharpness
        candidate.brightness = features.brightness or candidate.brightness
        window = subtitle_window(cues, candidate.t)
        vision_error = ""
        if self.settings.vision_configured and self.vision_llm is not None:
            try:
                return self._vision_review(candidate, window)
            except Exception as exc:
                vision_error = f"视觉模型审核失败：{type(exc).__name__}: {exc}"
        if self.llm is not None and self.llm.available() and self.settings.enable_llm_ocr_review and features.ocr_text.strip():
            try:
                decision = self._ocr_llm_review(candidate, features, window)
                if vision_error:
                    decision.reason = f"{vision_error}；已回退 OCR 文本审核。{decision.reason}"
                return decision
            except Exception as exc:
                prefix = f"{vision_error}；OCR 文本审核也失败" if vision_error else "OCR 文本审核失败"
                return self._local_or_unreviewed(candidate, features, f"{prefix}：{type(exc).__name__}: {exc}")
        if vision_error:
            return self._local_or_unreviewed(candidate, features, f"{vision_error}；无可用 OCR 文本，回退本地 CV。")
        return self._local_or_unreviewed(candidate, features, "")

    def _features(self, candidate: FrameCandidate) -> VisualFeatures:
        # Always read dimensions/layout metrics from the image. OCR text may already be cached on the candidate.
        features = analyze_frame(candidate.path, ocr=None, run_ocr=False)
        if candidate.ocr_text:
            features.ocr_text = candidate.ocr_text
            features.ocr_lines = [line for line in candidate.ocr_text.splitlines() if line.strip()]
            features.ocr_confidence = candidate.ocr_confidence
        elif self.ocr and self.ocr.available:
            text, lines, confidence, error = self.ocr.run(candidate.path)
            features.ocr_text = text
            features.ocr_lines = lines
            features.ocr_confidence = confidence
            features.ocr_error = error
        return features


    def _vision_review(self, candidate: FrameCandidate, window: str) -> CurationDecision:
        assert self.vision_llm is not None
        messages = [
            {"role": "system", "content": CURATOR_SYSTEM},
            vision_user_message(vlm_curator_user_prompt(t=candidate.t, subtitle_window=window), [candidate.path]),
        ]
        data = self.vision_llm.json_chat(
            messages,
            model=self.settings.vision_model,
            max_tokens=1400,
            temperature=0.1,
            timeout=self.settings.curator_timeout,
            retries=1,
        )
        return self._decision_from_json(candidate, data, "vlm")

    def _ocr_llm_review(self, candidate: FrameCandidate, features: VisualFeatures, window: str) -> CurationDecision:
        assert self.llm is not None
        messages = [
            {"role": "system", "content": OCR_CURATOR_SYSTEM},
            {
                "role": "user",
                "content": ocr_curator_user_prompt(
                    t=candidate.t,
                    subtitle_window=window,
                    ocr_text=features.ocr_text,
                    features={
                        "sharpness": features.sharpness,
                        "brightness": features.brightness,
                        "edge_density": features.edge_density,
                        "face_ratio": features.face_ratio,
                        "ocr_confidence": features.ocr_confidence,
                        "line_count": len(features.ocr_lines),
                    },
                    filename=Path(candidate.path).name,
                ),
            },
        ]
        data = self.llm.json_chat(
            messages,
            model=self.settings.text_model,
            max_tokens=1000,
            temperature=0.1,
            timeout=self.settings.curator_timeout,
            retries=0,
        )
        return self._decision_from_json(candidate, data, "ocr_text")

    def _local_or_unreviewed(self, candidate: FrameCandidate, features: VisualFeatures, fallback_error: str) -> CurationDecision:
        try:
            raw = local_curation(features, Path(candidate.path).name)
            decision = CurationDecision(
                frame=Path(candidate.path).name,
                t=candidate.t,
                verdict=str(raw.get("verdict", "drop")),
                has_content=bool(raw.get("has_content")) if raw.get("has_content") is not None else None,
                content_type=str(raw.get("content_type", "unknown")),
                legible=bool(raw.get("legible")) if raw.get("legible") is not None else None,
                duplicate_of=raw.get("duplicate_of"),
                is_face_or_transition=raw.get("is_face_or_transition"),
                reason=str(raw.get("reason", "")),
                caption_hint=str(raw.get("caption_hint", "")),
                review_mode="local_cv",
            )
            if fallback_error:
                decision.reason = f"{fallback_error}；{decision.reason}"
            if decision.verdict == "keep" and decision.legible is False and not self.settings.allow_unreviewed_images:
                decision.verdict = "unreviewed"
                decision.review_mode = "unreviewed"
                decision.reason = "仅有版面证据、没有可读内容，未进入 approved（需设置 CLASSMATE_ALLOW_UNREVIEWED_IMAGES=true 才允许布局图）。" + decision.reason
            return decision
        except Exception as exc:
            return CurationDecision(
                frame=Path(candidate.path).name,
                t=candidate.t,
                verdict="unreviewed",
                has_content=None,
                content_type="unknown",
                legible=None,
                reason=f"审核不可用：{type(exc).__name__}: {exc}",
                review_mode="unreviewed",
            )

    def _decision_from_json(self, candidate: FrameCandidate, data: dict[str, Any], mode: str) -> CurationDecision:
        def as_bool(value: Any) -> bool | None:
            if isinstance(value, bool):
                return value
            if value is None:
                return None
            if isinstance(value, str):
                return value.strip().lower() in {"true", "yes", "1"}
            return bool(value)

        verdict = str(data.get("verdict", "drop")).strip().lower()
        if verdict not in {"keep", "drop", "retry", "unreviewed"}:
            verdict = "drop"
        has_content = as_bool(data.get("has_content"))
        legible = as_bool(data.get("legible"))
        face = as_bool(data.get("is_face_or_transition"))
        duplicate = data.get("duplicate_of")
        if verdict == "keep" and (has_content is False or legible is False or face is True or duplicate):
            verdict = "drop"
        if verdict == "unreviewed":
            mode = "unreviewed"
        return CurationDecision(
            frame=Path(candidate.path).name,
            t=candidate.t,
            verdict=verdict,
            has_content=has_content,
            content_type=str(data.get("content_type", "unknown")),
            legible=legible,
            duplicate_of=str(duplicate) if duplicate else None,
            is_face_or_transition=face,
            reason=str(data.get("reason", "")).strip(),
            caption_hint=str(data.get("caption_hint", "")).strip(),
            review_mode=mode,
        )


def curation_metrics(decisions: list[CurationDecision]) -> dict[str, Any]:
    verdicts = Counter(d.verdict for d in decisions)
    modes = Counter(d.review_mode for d in decisions)
    retried = [d for d in decisions if d.attempts > 1]
    retry_success = [d for d in retried if d.verdict == "keep"]
    return {
        "total": len(decisions),
        "keep": verdicts.get("keep", 0),
        "drop": verdicts.get("drop", 0),
        "retry_exhausted": verdicts.get("retry", 0),
        "retry_rounds": sum(max(0, d.attempts - 1) for d in decisions),
        "unreviewed": verdicts.get("unreviewed", 0),
        "review_modes": dict(modes),
        "retry_decisions": len(retried),
        "retry_successes": len(retry_success),
        "retry_success_rate": round(len(retry_success) / len(retried), 4) if retried else None,
        "manual_image_usefulness_required": True,
        "note": "配图有用率必须由第一质检员看图统计，程序不会伪造这个数字。",
    }


def save_curation(work_dir: str | Path, decisions: list[CurationDecision]) -> dict[str, Any]:
    metrics = curation_metrics(decisions)
    atomic_write_json(
        Path(work_dir) / "curation.json",
        {"metrics": metrics, "decisions": [d.to_dict() for d in decisions]},
    )
    return metrics
