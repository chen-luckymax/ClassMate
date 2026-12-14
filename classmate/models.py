from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class SubtitleCue:
    start: float
    end: float
    text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SectionSpec:
    id: str
    index: int
    start: float
    end: float
    title_hint: str
    cues: list[SubtitleCue] = field(default_factory=list)

    @property
    def transcript(self) -> str:
        return "\n".join(cue.text for cue in self.cues if cue.text.strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "start": self.start,
            "end": self.end,
            "title_hint": self.title_hint,
            "cues": [c.to_dict() for c in self.cues],
        }


@dataclass(slots=True)
class FrameCandidate:
    path: str
    t: float
    source: str = "scene"
    sharpness: float = 0.0
    brightness: float = 0.0
    edge_density: float = 0.0
    face_ratio: float = 0.0
    ocr_text: str = ""
    ocr_confidence: float = 0.0
    duplicate_of: str | None = None
    prefilter_reason: str = ""
    kept: bool = True
    timestamp_uncertain: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CurationDecision:
    frame: str
    t: float
    verdict: str
    has_content: bool | None = None
    content_type: str = "unknown"
    legible: bool | None = None
    duplicate_of: str | None = None
    is_face_or_transition: bool | None = None
    reason: str = ""
    caption_hint: str = ""
    review_mode: str = "unreviewed"
    attempts: int = 0
    error: str = ""
    source_path: str = ""
    sharpness: float = 0.0
    ocr_text: str = ""
    ocr_confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SectionDraft:
    id: str
    index: int
    title: str
    start: float
    end: float
    markdown: str
    frames: list[CurationDecision] = field(default_factory=list)
    critic: dict[str, Any] = field(default_factory=dict)
    revisions: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "title": self.title,
            "start": self.start,
            "end": self.end,
            "markdown": self.markdown,
            "frames": [f.to_dict() if hasattr(f, "to_dict") else f for f in self.frames],
            "critic": self.critic,
            "revisions": self.revisions,
        }


@dataclass(slots=True)
class RunResult:
    run_id: str
    work_dir: str
    note_path: str
    timeline_path: str
    report_path: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
