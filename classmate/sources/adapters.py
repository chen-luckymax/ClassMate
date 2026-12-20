"""First-batch source adapters: Bilibili, YouTube, LocalFile, GenericUrl."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any, Protocol, Sequence
from urllib.parse import parse_qs, urlparse

from ..core.errors import ValidationError
from .models import SourceDescriptor, SubtitleTrack

_BVID_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
_AV_RE = re.compile(r"(?:^|/)(?:video/)?av(\d+)", re.IGNORECASE)
_EP_RE = re.compile(r"/bangumi/play/ep(\d+)", re.IGNORECASE)
_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".flv", ".mov", ".avi", ".m4v",
    ".mp3", ".wav", ".m4a", ".flac", ".ogg",
}
_SUBTITLE_EXTENSIONS = (".srt", ".vtt", ".json", ".json3")
_MAX_DURATION_SECONDS = 30 * 24 * 3600.0
MAX_FULL_HASH_BYTES = 64 * 1024 * 1024
_HASH_SAMPLE_BYTES = 1024 * 1024


def _finite_duration(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number) or number < 0 or number > _MAX_DURATION_SECONDS:
        return 0.0
    return number


def _text(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _clamp_page(value: Any) -> int:
    try:
        page = int(value)
    except (TypeError, ValueError):
        return 1
    if page < 1:
        return 1
    return min(page, 9999)


def _info_dict(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(metadata, dict):
        return {}
    nested = metadata.get("info")
    if isinstance(nested, dict):
        merged = dict(nested)
        for key, value in metadata.items():
            if key != "info" and key not in merged:
                merged[key] = value
        return merged
    return metadata


def _subtitle_tracks(info: dict[str, Any]) -> list[SubtitleTrack]:
    tracks: list[SubtitleTrack] = []
    seen: set[tuple[str, str, str]] = set()
    for field, source in (("subtitles", "manual"), ("automatic_captions", "auto")):
        mapping = info.get(field)
        if not isinstance(mapping, dict):
            continue
        for language in sorted(mapping):
            entries = mapping.get(language)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                fmt = _text(entry.get("ext"))
                url = _text(entry.get("url"))
                path = _text(entry.get("path"))
                if not url and not path:
                    continue
                key = (str(language), source, fmt or url or path)
                if key in seen:
                    continue
                seen.add(key)
                tracks.append(
                    SubtitleTrack(
                        language=str(language),
                        source=source,
                        format=fmt,
                        path=path,
                        url=url,
                    )
                )
                if len(tracks) >= 16:
                    return tracks
    return tracks


def _source_metadata(info: dict[str, Any], extras: dict[str, Any] | None = None) -> dict[str, Any]:
    selected: dict[str, Any] = {}
    for key in ("id", "title", "uploader", "channel", "duration", "webpage_url", "cid", "part", "width", "height"):
        value = info.get(key)
        if value is None or isinstance(value, (dict, list)):
            continue
        if isinstance(value, float) and not math.isfinite(value):
            continue
        selected[key] = value
    if extras:
        for key, value in extras.items():
            if value is not None and key not in selected:
                selected[key] = value
    return selected


class SourceAdapter(Protocol):
    platform: str

    def matches(self, source: str) -> bool: ...

    def resolve(self, source: str, metadata: dict[str, Any] | None = None) -> SourceDescriptor: ...


def _parse_bilibili(source: str) -> dict[str, Any] | None:
    text = source.strip()
    if re.fullmatch(r"BV[0-9A-Za-z]{10}", text):
        return {"bvid": text, "page": 1}
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if host == "b23.tv" or host.endswith(".b23.tv"):
        return {"short": True}
    if host != "bilibili.com" and not host.endswith(".bilibili.com"):
        return None
    page = _clamp_page((parse_qs(parsed.query).get("p") or [1])[0])
    bvid_match = _BVID_RE.search(parsed.path) or _BVID_RE.search(parsed.query)
    if bvid_match:
        return {"bvid": bvid_match.group(1), "page": page}
    av_match = re.search(r"/video/av(\d+)", parsed.path, re.IGNORECASE) or re.search(r"(?:^|&)aid=(\d+)", parsed.query)
    if av_match:
        return {"avid": av_match.group(1), "page": page}
    ep_match = _EP_RE.search(parsed.path)
    if ep_match:
        return {"epid": ep_match.group(1), "page": 1}
    return None


class BilibiliAdapter:
    platform = "bilibili"

    def matches(self, source: str) -> bool:
        return _parse_bilibili(source) is not None

    def resolve(self, source: str, metadata: dict[str, Any] | None = None) -> SourceDescriptor:
        parsed = _parse_bilibili(source)
        if parsed is None:
            raise ValidationError("不是可识别的哔哩哔哩链接")
        info = _info_dict(metadata)
        if parsed.get("short"):
            resolved_url = _text(metadata.get("resolved_url") if isinstance(metadata, dict) else "")
            if not resolved_url:
                raise ValidationError(
                    "b23.tv 短链需要先展开为视频链接",
                    details={"source": source, "field": "resolved_url"},
                )
            resolved = _parse_bilibili(resolved_url)
            if resolved is None or resolved.get("short"):
                raise ValidationError("b23.tv 短链展开结果不是哔哩哔哩视频链接")
            parsed = resolved
        warnings: list[str] = []
        if "bvid" in parsed:
            bvid = parsed["bvid"]
            page = parsed["page"]
            canonical = f"https://www.bilibili.com/video/{bvid}"
            if page > 1:
                canonical += f"?p={page}"
            source_key = f"bilibili:{bvid}:p{page}"
            course_key = f"bilibili:{bvid}"
            video_id = _text(info.get("id")) or bvid
            label = bvid
        elif "avid" in parsed:
            avid = parsed["avid"]
            page = parsed["page"]
            canonical = f"https://www.bilibili.com/video/av{avid}"
            if page > 1:
                canonical += f"?p={page}"
            source_key = f"bilibili:av{avid}:p{page}"
            course_key = f"bilibili:av{avid}"
            video_id = _text(info.get("id")) or f"av{avid}"
            label = f"av{avid}"
        else:
            epid = parsed["epid"]
            page = 1
            canonical = f"https://www.bilibili.com/bangumi/play/ep{epid}"
            source_key = f"bilibili:ep{epid}"
            course_key = source_key
            video_id = _text(info.get("id")) or f"ep{epid}"
            label = f"ep{epid}"
        tracks = _subtitle_tracks(info)
        if not tracks:
            warnings.append("未获取到公开字幕，将回退到本地语音转写")
        title = _text(info.get("title")) or f"哔哩哔哩视频 {label}"
        extras = {"bvid": parsed.get("bvid", ""), "page": page}
        return SourceDescriptor(
            source_key=source_key,
            platform="bilibili",
            kind="url",
            url=canonical,
            title=title,
            duration=_finite_duration(info.get("duration")),
            video_id=video_id,
            bvid=parsed.get("bvid", ""),
            page=page,
            course_key=course_key,
            uploader=_text(info.get("uploader")),
            capabilities={
                "can_download": True,
                "has_public_subtitles": bool(tracks),
                "drm_protected": False,
                "can_listen": True,
            },
            subtitle_tracks=tracks,
            metadata=_source_metadata(info, extras),
            warnings=warnings,
        )


def _parse_youtube(source: str) -> str | None:
    text = source.strip()
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    candidate = ""
    if host == "youtu.be":
        candidate = parsed.path.strip("/").split("/")[0]
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com"}:
        if parsed.path in {"/watch", "/watch/"}:
            candidate = (parse_qs(parsed.query).get("v") or [""])[0]
        else:
            parts = [part for part in parsed.path.split("/") if part]
            if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live", "v"}:
                candidate = parts[1]
    if candidate and _YOUTUBE_ID_RE.fullmatch(candidate):
        return candidate
    return None


class YouTubeAdapter:
    platform = "youtube"

    def matches(self, source: str) -> bool:
        return _parse_youtube(source) is not None

    def resolve(self, source: str, metadata: dict[str, Any] | None = None) -> SourceDescriptor:
        video_id = _parse_youtube(source)
        if not video_id:
            raise ValidationError("不是可识别的 YouTube 视频链接")
        info = _info_dict(metadata)
        tracks = _subtitle_tracks(info)
        warnings: list[str] = []
        if not tracks:
            warnings.append("未获取到公开字幕，将回退到本地语音转写")
        canonical = f"https://www.youtube.com/watch?v={video_id}"
        return SourceDescriptor(
            source_key=f"youtube:{video_id}",
            platform="youtube",
            kind="url",
            url=canonical,
            title=_text(info.get("title")) or f"YouTube 视频 {video_id}",
            duration=_finite_duration(info.get("duration")),
            video_id=video_id,
            page=1,
            course_key=f"youtube:{video_id}",
            uploader=_text(info.get("uploader")) or _text(info.get("channel")),
            capabilities={
                "can_download": True,
                "has_public_subtitles": bool(tracks),
                "drm_protected": False,
                "can_listen": True,
            },
            subtitle_tracks=tracks,
            metadata=_source_metadata(info),
            warnings=warnings,
        )


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_fingerprint(path: Path, size: int) -> tuple[str, str]:
    """Full sha256 for small files; bounded head+tail sample for large videos."""
    if size <= MAX_FULL_HASH_BYTES:
        return "full-sha256", _file_sha256(path)
    digest = hashlib.sha256()
    digest.update(f"size:{size}".encode("ascii"))
    with path.open("rb") as fh:
        digest.update(fh.read(_HASH_SAMPLE_BYTES))
        fh.seek(max(_HASH_SAMPLE_BYTES, size - _HASH_SAMPLE_BYTES))
        digest.update(fh.read(_HASH_SAMPLE_BYTES))
    return "sampled-sha256", digest.hexdigest()


class LocalFileAdapter:
    platform = "local"

    def __init__(self, allowed_roots: Sequence[Path] | None = None):
        self.allowed_roots = [Path(root).expanduser().resolve() for root in allowed_roots] if allowed_roots else []

    def matches(self, source: str) -> bool:
        text = source.strip()
        if not text or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
            return False
        try:
            return Path(text).expanduser().is_file()
        except OSError:
            return False

    def resolve(
        self,
        source: str,
        metadata: dict[str, Any] | None = None,
        *,
        allowed_roots: Sequence[Path] | None = None,
    ) -> SourceDescriptor:
        path = Path(source).expanduser()
        try:
            if not path.is_file():
                raise ValidationError("找不到本地媒体文件", details={"source": source})
            resolved = path.resolve()
        except OSError as exc:
            raise ValidationError("本地媒体文件无法读取", details={"source": source}) from exc
        roots = allowed_roots if allowed_roots is not None else self.allowed_roots
        if roots:
            resolved_roots = [Path(root).expanduser().resolve() for root in roots]
            if not any(resolved.is_relative_to(root) for root in resolved_roots):
                raise ValidationError("本地媒体路径不在允许范围内", details={"source": source})
        ext = resolved.suffix.lower()
        if ext not in _VIDEO_EXTENSIONS:
            raise ValidationError(
                "不支持的本地媒体格式",
                details={"source": source, "extension": ext},
            )
        try:
            size = resolved.stat().st_size
            hash_mode, digest = _file_fingerprint(resolved, size)
        except OSError as exc:
            raise ValidationError("本地媒体文件无法读取", details={"source": source}) from exc
        info = _info_dict(metadata)
        tracks: list[SubtitleTrack] = []
        warnings: list[str] = []
        explicit = info.get("subtitle_paths")
        if isinstance(explicit, list):
            for raw in explicit:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                sub = Path(raw).expanduser()
                try:
                    sub_resolved = sub.resolve()
                except OSError as exc:
                    raise ValidationError("字幕路径无法读取", details={"field": "subtitle_paths"}) from exc
                if sub_resolved.parent != resolved.parent or sub_resolved.suffix.lower() not in _SUBTITLE_EXTENSIONS:
                    raise ValidationError(
                        "字幕路径必须与媒体同目录且为受支持的字幕格式",
                        details={"field": "subtitle_paths"},
                    )
                if sub_resolved.is_file():
                    tracks.append(
                        SubtitleTrack(language="local", source="local", format=sub_resolved.suffix.lower().lstrip("."), path=str(sub_resolved))
                    )
                else:
                    raise ValidationError("找不到指定字幕文件", details={"field": "subtitle_paths"})
        if not tracks:
            for suffix in _SUBTITLE_EXTENSIONS:
                candidate = resolved.with_name(resolved.stem + suffix)
                try:
                    candidate_resolved = candidate.resolve()
                except OSError:
                    continue
                if not candidate.is_file():
                    continue
                if candidate_resolved.parent != resolved.parent:
                    warnings.append("跳过指向媒体目录外的同名字幕链接")
                    continue
                tracks.append(
                    SubtitleTrack(
                        language="local",
                        source="local",
                        format=suffix.lstrip("."),
                        path=str(candidate_resolved),
                    )
                )
        if not tracks:
            warnings.append("未发现同名字幕文件，将尝试本地语音转写")
        source_key = f"local:{digest[:16]}"
        metadata_out: dict[str, Any] = {
            "file_name": resolved.name,
            "size": size,
            "extension": ext,
            "hash_mode": hash_mode,
        }
        if hash_mode == "full-sha256":
            metadata_out["sha256"] = digest
        else:
            metadata_out["fingerprint"] = digest
        return SourceDescriptor(
            source_key=source_key,
            platform="local",
            kind="file",
            url="",
            title=_text(info.get("title")) or resolved.stem,
            duration=_finite_duration(info.get("duration")),
            video_id=digest[:16],
            page=1,
            local_path=str(resolved),
            course_key=source_key,
            uploader="",
            capabilities={
                "can_download": False,
                "has_public_subtitles": bool(tracks),
                "drm_protected": False,
                "can_listen": True,
            },
            subtitle_tracks=tracks,
            metadata=metadata_out,
            warnings=warnings,
        )


class GenericUrlAdapter:
    platform = "web"

    def matches(self, source: str) -> bool:
        return bool(re.match(r"^https?://", source.strip(), re.IGNORECASE))

    def resolve(self, source: str, metadata: dict[str, Any] | None = None) -> SourceDescriptor:
        parsed = urlparse(source.strip())
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https"} or not host:
            raise ValidationError("链接格式不合法", details={"source": source})
        normalized = parsed._replace(fragment="").geturl()
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
        info = _info_dict(metadata)
        return SourceDescriptor(
            source_key=f"web:{digest}",
            platform="web",
            kind="url",
            url=normalized,
            title=_text(info.get("title")) or host,
            duration=_finite_duration(info.get("duration")),
            video_id=digest,
            page=1,
            course_key=f"web:{digest}",
            uploader=_text(info.get("uploader")),
            capabilities={
                "can_download": False,
                "has_public_subtitles": False,
                "drm_protected": False,
                "can_listen": False,
            },
            subtitle_tracks=[],
            metadata={"host": host, "url": normalized},
            warnings=["通用链接仅记录来源，暂不支持自动抓取字幕"],
        )


class SourceAdapterRegistry:
    def __init__(self, adapters: list[SourceAdapter] | None = None):
        self.adapters: list[SourceAdapter] = list(
            adapters
            if adapters is not None
            else [LocalFileAdapter(), BilibiliAdapter(), YouTubeAdapter(), GenericUrlAdapter()]
        )

    def adapter_for(self, source: str) -> SourceAdapter:
        for adapter in self.adapters:
            try:
                if adapter.matches(source):
                    return adapter
            except Exception:
                continue
        raise ValidationError("无法识别的来源", details={"source": source})

    def resolve(
        self,
        source: str,
        metadata: dict[str, Any] | None = None,
        *,
        allowed_roots: Sequence[Path] | None = None,
    ) -> SourceDescriptor:
        if not isinstance(source, str) or not source.strip():
            raise ValidationError("source 不能为空", details={"field": "source"})
        adapter = self.adapter_for(source.strip())
        if isinstance(adapter, LocalFileAdapter):
            return adapter.resolve(source.strip(), metadata, allowed_roots=allowed_roots)
        return adapter.resolve(source.strip(), metadata)


default_registry = SourceAdapterRegistry()


def resolve_source(
    source: str,
    metadata: dict[str, Any] | None = None,
    *,
    allowed_roots: Sequence[Path] | None = None,
) -> SourceDescriptor:
    return default_registry.resolve(source, metadata, allowed_roots=allowed_roots)