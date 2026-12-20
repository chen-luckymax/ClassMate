"""Typed source descriptors produced by source adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SubtitleTrack:
    language: str
    source: str = "manual"
    format: str = ""
    path: str = ""
    url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "source": self.source,
            "format": self.format,
            "path": self.path,
            "url": self.url,
        }


@dataclass
class SourceDescriptor:
    source_key: str
    platform: str
    kind: str
    url: str
    title: str
    duration: float = 0.0
    video_id: str = ""
    bvid: str = ""
    page: int = 1
    local_path: str = ""
    course_key: str = ""
    uploader: str = ""
    capabilities: dict[str, bool] = field(default_factory=dict)
    subtitle_tracks: list[SubtitleTrack] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.course_key:
            self.course_key = self.source_key
        if not self.page or self.page < 1:
            self.page = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_key": self.source_key,
            "platform": self.platform,
            "kind": self.kind,
            "url": self.url,
            "title": self.title,
            "duration": self.duration,
            "video_id": self.video_id,
            "bvid": self.bvid,
            "page": self.page,
            "local_path": self.local_path,
            "course_key": self.course_key,
            "uploader": self.uploader,
            "capabilities": dict(self.capabilities),
            "subtitle_tracks": [track.to_dict() for track in self.subtitle_tracks],
            "metadata": dict(self.metadata),
            "warnings": list(self.warnings),
        }