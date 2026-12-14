from __future__ import annotations

import json
import os
import re
import shutil
import sys
import sysconfig
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np

from .config import Settings
from .models import FrameCandidate, SectionSpec, SubtitleCue
from .scenarios import NoteScenario, scenario_for
from .utils import (
    apply_cue_term_fixes,
    atomic_write_json,
    bvid_from_url,
    command_display,
    parse_timestamp,
    run_command,
    safe_slug,
    strip_subtitle_markup,
    video_duration_from_ffmpeg_output,
    imread_unicode,
    imwrite_unicode,
)
from .visual import OCRRunner, VisualFeatures, analyze_frame


SUBTITLE_SUFFIXES = {".srt", ".vtt", ".json", ".json3", ".ass", ".ssa"}
_WHISPER_CACHE: dict[tuple[str, str, str], Any] = {}


def ffmpeg_cmd(settings: Settings, *args: str) -> list[str]:
    base = [settings.ffmpeg] if isinstance(settings.ffmpeg, str) else list(settings.ffmpeg)
    return base + list(args)


def ytdlp_cmd(settings: Settings, *args: str) -> list[str]:
    base = [settings.ytdlp] if isinstance(settings.ytdlp, str) else list(settings.ytdlp)
    return base + list(args)


def ffmpeg_available(settings: Settings) -> bool:
    try:
        proc = run_command(ffmpeg_cmd(settings, "-version"), timeout=8)
        return proc.returncode == 0
    except Exception:
        return False


def probe_duration(video_path: str | Path, settings: Settings) -> float:
    if ffmpeg_available(settings):
        proc = run_command(ffmpeg_cmd(settings, "-hide_banner", "-i", str(video_path)), timeout=30)
        duration = video_duration_from_ffmpeg_output(proc.stderr or "") or video_duration_from_ffmpeg_output(proc.stdout or "")
        if duration:
            return duration
    cap = cv2.VideoCapture(str(video_path))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
        frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        return frames / fps if fps > 0 and frames > 0 else 0.0
    finally:
        cap.release()


def prepare_source(
    source: str,
    work_dir: str | Path,
    settings: Settings,
    *,
    subtitle_path: str | Path | None = None,
    cookies: str | Path | None = None,
    cookies_from_browser: str | None = None,
    download_sections: str | None = None,
) -> dict[str, Any]:
    """Resolve a local file or a URL into the one shape the rest of the run reads."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    local = Path(source)
    if local.exists() and local.is_file():
        return _local_source(local, subtitle_path, warnings)
    if not re.match(r"^https?://", source, flags=re.I):
        raise FileNotFoundError(f"找不到本地文件，也不是 http(s) 链接：{source}")

    download_dir = work_dir / "download"
    download_dir.mkdir(parents=True, exist_ok=True)
    args = _ytdlp_args(
        settings,
        source,
        download_dir,
        subtitle_path=subtitle_path,
        cookies=cookies,
        cookies_from_browser=cookies_from_browser,
        download_sections=download_sections,
    )
    log = _run_ytdlp(settings, args, download_dir)
    return _collect_download(download_dir, source, subtitle_path, warnings, log)


def _local_source(source_path: Path, subtitle_path: str | Path | None, warnings: list[str]) -> dict[str, Any]:
    """A file on disk needs no download; look for sibling subtitle files."""
    video_id = safe_slug(source_path.stem, "local_video")
    video_path = source_path.resolve()
    title = source_path.stem
    subtitles: list[Path] = []
    if subtitle_path:
        subtitles = [Path(subtitle_path)]
    else:
        for suffix in ("*.srt", "*.vtt", "*.json", "*.json3"):
            subtitles.extend(sorted(source_path.parent.glob(source_path.stem + suffix)))
    return {
        "video_id": video_id,
        "title": title,
        "video_path": str(video_path),
        "source_url": "",
        "local_source": str(video_path),
        "subtitle_files": [str(p) for p in subtitles],
        "warnings": warnings,
    }


def _ytdlp_args(
    settings: Settings,
    source: str,
    download_dir: Path,
    *,
    subtitle_path: str | Path | None,
    cookies: str | Path | None,
    cookies_from_browser: str | None,
    download_sections: str | None,
) -> list[str]:
    """Build the yt-dlp command line. One place per flag, so a new flag cannot
    land on only one of the two call sites."""
    outtmpl = str(download_dir / "%(id)s.%(ext)s")
    format_selector = "bv*[height<=720]+ba/b[height<=720]/b" if ffmpeg_available(settings) else "b[height<=720]/b"
    args = [
        "--no-playlist",
        "--write-info-json",
        "-o",
        outtmpl,
    ]
    if subtitle_path:
        args.append("--no-write-subs")
    else:
        args.extend(
            [
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs",
                "zh-Hans,zh-CN,zh,en",
                "--sub-format",
                "srt/vtt/json3/best",
                "--encoding",
                "utf-8",
            ]
        )
    args.extend(
        [
            "-f",
            format_selector,
        ]
    )
    if ffmpeg_available(settings):
        args[args.index("-f") + 2:args.index("-f") + 2] = ["--merge-output-format", "mp4"]
    if isinstance(settings.ffmpeg, str):
        args.extend(["--ffmpeg-location", str(Path(settings.ffmpeg))])
    elif settings.ffmpeg:
        args.extend(["--ffmpeg-location", str(Path(settings.ffmpeg[0]))])
    if download_sections:
        args.extend(["--download-sections", download_sections, "--force-keyframes-at-cuts"])
    if cookies_from_browser:
        # yt-dlp can read the browser's own cookie store. Prefer this over a
        # manually exported cookies.txt; Edge's database may still be locked.
        args.extend(["--cookies-from-browser", str(cookies_from_browser)])
    elif cookies:
        args.extend(["--cookies", str(cookies)])
    args.append(source)
    return args


def _run_ytdlp(settings: Settings, args: list[str], download_dir: Path) -> str:
    proc = run_command(ytdlp_cmd(settings, *args), timeout=1200)
    log = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0 and not any(download_dir.glob("*")):
        raise RuntimeError(f"yt-dlp 下载失败（退出码 {proc.returncode}）：{log[-3000:]}")
    return log


def _collect_download(
    download_dir: Path,
    source: str,
    subtitle_path: str | Path | None,
    warnings: list[str],
    log: str,
) -> dict[str, Any]:
    """Pick the real video, the info file and the subtitles out of the download dir."""
    videos = sorted([p for p in download_dir.iterdir() if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".flv"}], key=lambda p: p.stat().st_size, reverse=True)
    if not videos:
        raise RuntimeError(f"yt-dlp 没有产出视频文件：{log[-2000:]}")
    video_path = videos[0]
    info_files = sorted(download_dir.glob("*.info.json"))
    info: dict[str, Any] = {}
    if info_files:
        try:
            info = json.loads(info_files[0].read_text(encoding="utf-8"))
        except Exception as exc:
            warnings.append(f"读取 yt-dlp info.json 失败：{exc}")
    video_id = str(info.get("id") or safe_slug(video_path.stem, "video"))
    title = str(info.get("title") or video_id)
    subs = sorted(
        [
            p
            for p in download_dir.iterdir()
            if p.suffix.lower() in SUBTITLE_SUFFIXES and not p.name.endswith(".info.json")
        ],
        key=lambda p: p.name,
    )
    if not subs:
        warnings.append("yt-dlp 没有下载到字幕，后续会尝试本地语音转写")
    if subtitle_path:
        provided = Path(subtitle_path)
        if provided.exists():
            subs = [provided]
            warnings = [w for w in warnings if "没有下载到字幕" not in w]
        else:
            warnings.append(f"指定字幕不存在：{provided}")
    warning_lines = [
        line.strip()
        for line in log.splitlines()
        if "WARNING:" in line or "ERROR:" in line
    ]
    if warning_lines:
        warnings.append("yt-dlp: " + " | ".join(warning_lines[-3:])[-1200:])
    return {
        "video_id": video_id,
        "title": title,
        "video_path": str(video_path.resolve()),
        "source_url": source,
        "bvid": bvid_from_url(source),
        "local_source": "",
        "subtitle_files": [str(p) for p in subs],
        "warnings": warnings,
        "info": {k: info.get(k) for k in ("id", "title", "uploader", "duration", "webpage_url") if k in info},
    }


def parse_subtitle_file(path: str | Path) -> list[SubtitleCue]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".srt", ".vtt"}:
        return parse_srt_vtt(path.read_text(encoding="utf-8-sig", errors="replace"))
    if suffix in {".json", ".json3"}:
        return parse_json_subtitle(path.read_text(encoding="utf-8", errors="replace"))
    return parse_srt_vtt(path.read_text(encoding="utf-8-sig", errors="replace"))


def parse_srt_vtt(text: str) -> list[SubtitleCue]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", text.strip())
    cues: list[SubtitleCue] = []
    for block in blocks:
        lines = [line for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        time_idx = -1
        for idx, line in enumerate(lines):
            if "-->" in line:
                time_idx = idx
                break
        if time_idx < 0:
            continue
        times = lines[time_idx].split("-->")
        if len(times) != 2:
            continue
        start = parse_timestamp(times[0].strip().split()[0])
        end = parse_timestamp(times[1].strip().split()[0])
        content = strip_subtitle_markup(" ".join(lines[time_idx + 1 :]))
        if content:
            cues.append(SubtitleCue(start=start, end=max(start, end), text=content))
    return merge_cues(cues)


def parse_json_subtitle(text: str) -> list[SubtitleCue]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    cues: list[SubtitleCue] = []
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        for event in data["events"]:
            if not isinstance(event, dict):
                continue
            start = float(event.get("tStartMs", 0) or 0) / 1000.0
            duration = float(event.get("dDurationMs", 2000) or 2000) / 1000.0
            segs = event.get("segs") or []
            body = "".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict))
            body = strip_subtitle_markup(body)
            if body:
                cues.append(SubtitleCue(start=start, end=start + max(0.0, duration), text=body))
        if cues:
            return merge_cues(cues)
    events = data.get("body") if isinstance(data, dict) else None
    if isinstance(events, list):
        for event in events:
            if not isinstance(event, dict):
                continue
            start = float(event.get("from", event.get("start", 0)) or 0)
            end = float(event.get("to", event.get("end", start + 2)) or (start + 2))
            body = event.get("body") or event.get("content") or ""
            if isinstance(body, list):
                body = "".join(str(item.get("content", item.get("text", ""))) if isinstance(item, dict) else str(item) for item in body)
            body = strip_subtitle_markup(str(body))
            if body:
                cues.append(SubtitleCue(start=start, end=max(start, end), text=body))
        return merge_cues(cues)
    if isinstance(data, dict):
        for key in ("cues", "segments", "subtitles", "items"):
            value = data.get(key)
            if isinstance(value, list):
                for item in value:
                    if not isinstance(item, dict):
                        continue
                    start = float(item.get("start", item.get("from", 0)) or 0)
                    end = float(item.get("end", item.get("to", start + 2)) or start + 2)
                    body = strip_subtitle_markup(str(item.get("text", item.get("content", ""))))
                    if body:
                        cues.append(SubtitleCue(start=start, end=max(start, end), text=body))
                break
    return merge_cues(cues)


def merge_cues(cues: Iterable[SubtitleCue], gap: float = 0.35) -> list[SubtitleCue]:
    out: list[SubtitleCue] = []
    for cue in sorted(cues, key=lambda c: (c.start, c.end)):
        if not cue.text.strip():
            continue
        if out and cue.start <= out[-1].end + gap and len(out[-1].text) < 180:
            out[-1].end = max(out[-1].end, cue.end)
            out[-1].text = (out[-1].text + " " + cue.text).strip()
        else:
            out.append(SubtitleCue(start=max(0.0, cue.start), end=max(cue.start, cue.end), text=cue.text.strip()))
    return out


def make_sections(cues: list[SubtitleCue], target_seconds: int = 150, max_seconds: int = 240) -> list[SectionSpec]:
    if not cues:
        return []
    sections: list[SectionSpec] = []
    current: list[SubtitleCue] = []
    current_start = cues[0].start
    for cue in cues:
        if not current:
            current = [cue]
            current_start = cue.start
            continue
        gap = max(0.0, cue.start - current[-1].end)
        duration = cue.end - current_start
        long_enough = duration >= target_seconds
        natural_break = gap >= 1.2 and duration >= target_seconds * 0.75
        hard_break = duration >= max_seconds
        if hard_break or long_enough or natural_break:
            sections.append(_section_from_cues(current, len(sections) + 1, current_start))
            current = [cue]
            current_start = cue.start
        else:
            current.append(cue)
    if current:
        sections.append(_section_from_cues(current, len(sections) + 1, current_start))
    return sections


def _section_from_cues(cues: list[SubtitleCue], index: int, start: float) -> SectionSpec:
    first = cues[0].text.strip()
    title_hint = re.sub(r"\s+", " ", first)[:60] or f"第 {index} 节"
    return SectionSpec(
        id=f"section_{index:03d}",
        index=index,
        start=max(0.0, start),
        end=max(start, cues[-1].end),
        title_hint=title_hint,
        cues=cues,
    )


def load_subtitles(
    video_info: dict[str, Any],
    settings: Settings,
    progress=None,
    scenario: NoteScenario | None = None,
) -> tuple[list[SubtitleCue], dict[str, Any]]:
    scenario = scenario or scenario_for(settings)
    # Term fixes are course vocabulary too (封封→枫枫, 构源→Go语言). Applying
    # them to a meeting subtitle rewrites real names/systems, so non-course
    # scenarios skip the whole replacement table.
    term_fixes = settings.asr_term_fixes if scenario.asr_course_terms else {}
    candidates: list[tuple[str, list[SubtitleCue]]] = []
    for path in video_info.get("subtitle_files", []):
        try:
            cues = parse_subtitle_file(path)
            if cues:
                candidates.append((path, cues))
        except Exception as exc:
            video_info.setdefault("warnings", []).append(f"解析字幕失败 {path}: {exc}")
    if candidates:
        path, cues = _select_subtitle_track(candidates, getattr(settings, "asr_language", "auto"))
        cues = apply_cue_term_fixes(cues, term_fixes)
        return cues, {
            "mode": "subtitle_file",
            "path": path,
            "cue_count": len(cues),
            "selected_language": _subtitle_language(path, cues),
            "asr_course_terms": scenario.asr_course_terms,
        }
    video_path = video_info.get("video_path")
    if not video_path:
        raise RuntimeError("没有字幕文件，也没有可转写的视频文件")
    try:
        cues = transcribe_with_whisper(video_path, settings, progress=progress, scenario=scenario)
        cues = apply_cue_term_fixes(cues, term_fixes)
        return cues, {
            "mode": "whisper",
            "path": "",
            "cue_count": len(cues),
            "model": settings.whisper_model,
            "asr_course_terms": scenario.asr_course_terms,
        }
    except Exception as exc:
        raise RuntimeError(
            "没有可用字幕。请在开始处理时提供 .srt/.vtt/.json 字幕，或安装 faster-whisper 并允许下载模型。"
            f"\n本地转写失败：{type(exc).__name__}: {exc}"
        ) from exc


def _select_subtitle_track(
    candidates: list[tuple[str, list[SubtitleCue]]],
    preferred_language: str | None,
) -> tuple[str, list[SubtitleCue]]:
    """Pick a matching-language subtitle before falling back to the longest one.

    yt-dlp names translated tracks like ``video.en.srt`` next to the Chinese
    original. Choosing the largest file made a short English auto-translation
    win sometimes, and the note then quoted the wrong language.
    """
    preferred = (preferred_language or "auto").strip().lower()

    def tag_score(path: str) -> int:
        name = Path(path).name.lower()
        if preferred.startswith("zh"):
            markers = ("zh-hans", "zh-cn", "zh_cn", ".zh.", ".chs.", ".chi.", "中文", "简体")
        elif preferred.startswith("en"):
            markers = (".en.", "_en.", ".eng.", "english", "英文")
        else:
            return 0
        return 2 if any(marker in name for marker in markers) else 0

    def text_score(cues: list[SubtitleCue]) -> float:
        text = "".join(cue.text for cue in cues)
        if not text:
            return 0.0
        cjk = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
        return cjk / len(text)

    def rank(item: tuple[str, list[SubtitleCue]]) -> tuple[int, float, int]:
        path, cues = item
        # Explicit language wins; within the same bucket prefer the track whose
        # text actually looks like that language, then the longer transcript.
        return (tag_score(path), text_score(cues) if preferred.startswith("zh") else 0.0, sum(len(c.text) for c in cues))

    return max(candidates, key=rank)


def _subtitle_language(path: str, cues: list[SubtitleCue]) -> str:
    name = Path(path).name.lower()
    if any(marker in name for marker in ("zh-hans", "zh-cn", "zh_cn", ".zh.", ".chs.", "中文", "简体")):
        return "zh"
    if any(marker in name for marker in (".en.", "_en.", ".eng.", "english")):
        return "en"
    text = "".join(cue.text for cue in cues)
    cjk = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
    return "zh" if cjk and cjk / max(1, len(text)) >= 0.2 else "unknown"


def _asr_language_args(
    settings: Settings, scenario: NoteScenario | None = None
) -> tuple[str | None, str | None]:
    """Resolve the Whisper language and prompt.

    Auto-detection must not carry the Chinese hotword prompt: on a real English
    lecture the prompt made the first 30 seconds come out as garbage before the
    model switched to English. Explicit zh keeps the course vocabulary, but only
    for a scenario that owns that vocabulary — a meeting must not be primed with
    goroutine/channel or the lecturer's name.
    """
    scenario = scenario or scenario_for(settings)
    value = str(getattr(settings, "asr_language", "auto") or "auto").strip().lower()
    language = None if value in {"", "auto", "detect"} else value
    prompt = None
    if language and language.startswith("zh") and scenario.asr_course_terms:
        prompt = (settings.whisper_hotwords or "").strip() or None
    return language, prompt


_DLL_HANDLES: list[Any] = []


def _add_nvidia_dll_dirs() -> None:
    """Make pip-installed CUDA runtime DLLs visible to CTranslate2 on Windows.

    CUDA wheels put cublas64_12.dll / cudnn*.dll under
    site-packages/nvidia/<package>/bin. CTranslate2 loads them by name, so both
    the DLL search path and PATH need the directories. Keep the handles alive:
    Windows removes a directory from the search path when its handle is closed.
    """
    if os.name != "nt":
        return
    try:
        purelib = Path(sysconfig.get_path("purelib"))
    except Exception:
        return
    for package in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc"):
        bin_dir = purelib / "nvidia" / package / "bin"
        if not bin_dir.is_dir():
            continue
        try:
            _DLL_HANDLES.append(os.add_dll_directory(str(bin_dir)))
        except Exception:
            pass
        current = os.environ.get("PATH", "")
        os.environ["PATH"] = str(bin_dir) + (os.pathsep + current if current else "")


def cuda_runtime_status() -> dict[str, bool]:
    """Report whether the optional NVIDIA wheels actually contain their DLLs."""
    try:
        purelib = Path(sysconfig.get_path("purelib"))
    except Exception:
        return {}
    patterns = {
        "cublas": "cublas64_*.dll",
        "cudnn": "cudnn64_*.dll",
        "cuda_runtime": "cudart64_*.dll",
        "cuda_nvrtc": "nvrtc64_*.dll",
    }
    status: dict[str, bool] = {}
    for package, pattern in patterns.items():
        bin_dir = purelib / "nvidia" / package / "bin"
        status[package] = bool(bin_dir.is_dir() and any(bin_dir.glob(pattern)))
    return status


def _asr_runtime(settings: Settings) -> tuple[str, str]:
    """Pick GPU when available, with a CPU fallback and a compute type."""
    device = str(getattr(settings, "asr_device", "auto") or "auto").strip().lower()
    if device in {"", "auto"}:
        try:
            import ctranslate2

            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    compute = str(getattr(settings, "asr_compute_type", "auto") or "auto").strip().lower()
    if compute in {"", "auto"}:
        compute = "int8_float16" if device == "cuda" else "int8"
    return device, compute


def _asr_candidates(settings: Settings) -> list[tuple[str, str]]:
    device, compute = _asr_runtime(settings)
    candidates = [(device, compute)]
    if device == "cuda":
        candidates.append(("cpu", "int8"))
    return candidates


def _load_whisper_model(settings: Settings, device: str, compute_type: str):
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from faster_whisper import WhisperModel

    model_dir = settings.data_dir / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    local = model_dir / f"faster-whisper-{settings.whisper_model}"
    usable_local = (
        (local / "model.bin").exists()
        and (local / "config.json").exists()
        and (local / "config.json").stat().st_size > 0
    )
    key = (settings.whisper_model, device, compute_type)
    cached = _WHISPER_CACHE.get(key)
    if cached is not None:
        return cached
    if usable_local:
        model = WhisperModel(str(local), device=device, compute_type=compute_type)
    else:
        model = WhisperModel(
            settings.whisper_model,
            device=device,
            compute_type=compute_type,
            download_root=str(model_dir),
        )
    _WHISPER_CACHE[key] = model
    return model


def _run_whisper(
    model,
    video_path: str | Path,
    settings: Settings,
    language: str | None,
    prompt: str | None,
    progress=None,
    beam_size: int | None = None,
) -> list[SubtitleCue]:
    segments, info = model.transcribe(
        str(video_path),
        vad_filter=True,
        beam_size=max(1, int(beam_size or settings.whisper_beam_size)),
        language=language,
        # Priming the decoder with the course's own vocabulary is the difference
        # between 递归法 and 复讯法, and that difference decided whether the note
        # explained the right concept at all. Only do it when the course is
        # explicitly Chinese; auto-detection gets no prompt.
        initial_prompt=prompt,
        condition_on_previous_text=False,
    )
    duration = float(getattr(info, "duration", 0.0) or 0.0)
    cues: list[SubtitleCue] = []
    last_percent = -3
    for seg in segments:
        cues.append(SubtitleCue(start=float(seg.start), end=float(seg.end), text=strip_subtitle_markup(seg.text)))
        if progress and duration > 0:
            percent = min(99, int(float(seg.end) / duration * 100))
            if percent >= last_percent + 3:
                last_percent = percent
                progress(percent / 100)
    if progress:
        progress(1.0)
    return cues


def _detect_whisper_language(model, video_path: str | Path) -> tuple[str, float]:
    """Detect the spoken language once, before applying a Chinese hotword prompt.

    A Chinese course needs the Go vocabulary; an English course must not get a
    Chinese prompt. Detecting first gives us both without forcing zh globally.
    """
    from faster_whisper.audio import decode_audio

    audio = decode_audio(str(video_path), sampling_rate=16000)
    language, probability, _all = model.detect_language(
        audio,
        vad_filter=True,
        language_detection_segments=1,
    )
    return str(language or "").lower(), float(probability or 0.0)


def transcribe_with_whisper(
    video_path: str | Path,
    settings: Settings,
    progress=None,
    scenario: NoteScenario | None = None,
) -> list[SubtitleCue]:
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    scenario = scenario or scenario_for(settings)
    # The persistent worker is the fast path and the only path that reuses the
    # loaded model across CLI processes. A worker miss must not break ASR, so
    # every failure below falls through to the historical in-process path.
    try:
        from .asr_worker import transcribe_via_worker

        language, initial_prompt = _asr_language_args(settings, scenario)
        worker_cues = transcribe_via_worker(
            video_path,
            settings,
            language=language or "auto",
            hotwords=initial_prompt or "",
            progress=progress,
        )
        if worker_cues is not None:
            return merge_cues(worker_cues)
    except Exception as exc:
        print(f"[asr] worker unavailable, using in-process model: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    try:
        import faster_whisper  # noqa: F401
    except Exception as exc:
        raise RuntimeError("faster-whisper 未安装") from exc
    _add_nvidia_dll_dirs()
    language, initial_prompt = _asr_language_args(settings, scenario)
    auto_language = language is None
    errors: list[str] = []
    for device, compute_type in _asr_candidates(settings):
        try:
            model = _load_whisper_model(settings, device, compute_type)
            run_language, run_prompt = language, initial_prompt
            if auto_language:
                try:
                    detected, probability = _detect_whisper_language(model, video_path)
                    if detected:
                        run_language = detected
                    if detected.startswith("zh") and probability >= 0.5 and scenario.asr_course_terms:
                        run_prompt = (settings.whisper_hotwords or "").strip() or None
                except Exception:
                    pass
            cues = _run_whisper(model, video_path, settings, run_language, run_prompt, progress=progress)
            return merge_cues(cues)
        except Exception as exc:
            errors.append(f"{device}/{compute_type}: {type(exc).__name__}: {exc}")
            if device == "cuda":
                print(f"[asr] CUDA failed, falling back to CPU: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            continue
    model_dir = settings.data_dir / "models"
    local = model_dir / f"faster-whisper-{settings.whisper_model}"
    raise RuntimeError(
        f"转写模型 {settings.whisper_model} 不可用：本地没有完整副本，下载也失败。"
        f"\n国内直连 huggingface.co 会被拒绝，需设 HF_ENDPOINT=https://hf-mirror.com；"
        f"\n或把完整模型放到 {local}（需含 model.bin / config.json / tokenizer.json / vocabulary.txt）。"
        f"\n尝试记录：{' | '.join(errors)}"
    )


def subtitle_window(cues: list[SubtitleCue], t: float, before: float = 10.0, after: float = 10.0, limit: int = 1800) -> str:
    selected = [c.text for c in cues if c.end >= t - before and c.start <= t + after]
    text = " ".join(selected).strip()
    return text[-limit:] if len(text) > limit else text


def extract_frames(video_path: str | Path, out_dir: str | Path, settings: Settings, duration: float = 0.0, ocr: OCRRunner | None = None) -> list[FrameCandidate]:
    out_dir = Path(out_dir)
    scene_dir = out_dir / "scene"
    interval_dir = out_dir / "interval"
    for directory in (scene_dir, interval_dir):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True, exist_ok=True)
    duration = duration or probe_duration(video_path, settings)
    if ffmpeg_available(settings):
        scene_frames = _extract_scene(video_path, scene_dir, settings, duration)
        interval_frames = _extract_interval(video_path, interval_dir, settings, duration)
    else:
        scene_frames, interval_frames = [], []
    if not scene_frames and not interval_frames:
        scene_frames = _extract_cv2(video_path, scene_dir, duration)
    merged: dict[str, FrameCandidate] = {}
    for frame in scene_frames + interval_frames:
        key = str(frame.path)
        if key not in merged:
            merged[key] = frame
    candidates = sorted(merged.values(), key=lambda f: f.t)
    return quality_and_dedupe(candidates, ocr=ocr)


def _extract_scene(video_path: str | Path, out_dir: Path, settings: Settings, duration: float) -> list[FrameCandidate]:
    args = [
        "-hide_banner", "-y", "-i", str(video_path),
        "-vf", "select='gt(scene,0.30)',showinfo",
        "-vsync", "vfr", "-q:v", "2",
        str(out_dir / "scene_%05d.jpg"),
    ]
    proc = run_command(ffmpeg_cmd(settings, *args), timeout=1800)
    times = [float(x) for x in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", proc.stderr or "")]
    paths = sorted(out_dir.glob("scene_*.jpg"))
    if not paths:
        return []
    uncertain = False
    if len(times) != len(paths):
        # Do not silently pretend these timestamps are exact: map what ffmpeg reported
        # proportionally and mark the frame so the report can warn about it.
        uncertain = True
        if times and len(times) > 1 and len(paths) > 1:
            scaled = []
            for idx in range(len(paths)):
                pos = idx * (len(times) - 1) / (len(paths) - 1)
                scaled.append(times[int(round(pos))])
            times = scaled
        elif times:
            times = [times[0]] * len(paths)
        else:
            times = [duration * (idx + 1) / (len(paths) + 1) for idx in range(len(paths))]
    return [
        FrameCandidate(
            path=str(p),
            t=max(0.0, times[idx] if idx < len(times) else duration),
            source="scene",
            timestamp_uncertain=uncertain,
        )
        for idx, p in enumerate(paths)
    ]


def _extract_interval(video_path: str | Path, out_dir: Path, settings: Settings, duration: float, interval: int = 60) -> list[FrameCandidate]:
    args = [
        "-hide_banner", "-y", "-i", str(video_path),
        "-vf", f"fps=1/{interval}", "-q:v", "2",
        str(out_dir / "min_%05d.jpg"),
    ]
    run_command(ffmpeg_cmd(settings, *args), timeout=1800)
    paths = sorted(out_dir.glob("min_*.jpg"))
    return [FrameCandidate(path=str(p), t=min(duration, idx * interval), source="interval") for idx, p in enumerate(paths)]


def _dhash(gray: np.ndarray) -> int:
    """64-bit difference hash: cheap structural fingerprint for duplicate screening."""
    small = cv2.resize(gray, (9, 8)).astype(np.float32)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bool(bit))
    return value


def _hamming(a: int, b: int) -> int:
    return int((a ^ b).bit_count())


def _text_grams(text: str) -> set[str]:
    from .utils import normalize_compare_text

    norm = normalize_compare_text(text)
    if len(norm) < 2:
        return set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def text_similarity(a: str, b: str) -> float:
    """Character-bigram Jaccard. Language-agnostic and fast enough for 60 frames."""
    ga, gb = _text_grams(a), _text_grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def _text_grew_meaningfully(new_text: str, old_text: str) -> bool:
    """True when the new frame carries clearly more text (slide being typed on).

    Measured on normalized characters. A small OCR wobble should not count as new
    content, so require either 12+ extra characters or a 12% increase.
    """
    from .utils import normalize_compare_text

    new_len = len(normalize_compare_text(new_text))
    old_len = len(normalize_compare_text(old_text))
    if old_len == 0:
        return new_len >= 12
    return new_len - old_len >= max(12, int(old_len * 0.12))


def _duplicate_match(
    candidate: FrameCandidate,
    small: np.ndarray,
    kept: list[dict[str, Any]],
) -> tuple[dict[str, Any], str] | None:
    """Return the earlier kept frame this one duplicates, plus a human reason.

    Evidence order matters: text first, pixels only as a strict last resort.
    Measured on real slides, two *different* slides with the same layout differ by
    only ~3.3 on a 16x16 gray grid and 1 bit in dHash, so visual distance alone must
    never decide a drop. OCR text similarity is the reliable signal.
    """
    for prev in kept:
        if candidate.ocr_text.strip() and prev["ocr_text"].strip():
            sim = text_similarity(candidate.ocr_text, prev["ocr_text"])
            if sim >= 0.82 and not _text_grew_meaningfully(candidate.ocr_text, prev["ocr_text"]):
                return prev, f"OCR 文本与已保留帧重合 {sim:.0%}，没有新增内容"
            continue
        if candidate.ocr_text.strip() or prev["ocr_text"].strip():
            # One side has text, the other does not: cannot prove duplication.
            continue
        # Both frames have no OCR text (diagrams, photos). Only an almost pixel
        # identical frame counts as a duplicate. 64x64 is deliberate: at 16x16 a slide
        # with two new lines is indistinguishable from the original (diff 0.01), which
        # would silently kill real teaching content.
        diff = float(np.abs(small - prev["small"]).mean())
        if diff < 0.6:
            return prev, f"画面与已保留帧几乎逐像素相同（差 {diff:.2f}）"
    return None


def quality_and_dedupe(candidates: list[FrameCandidate], ocr: OCRRunner | None = None) -> list[FrameCandidate]:
    analyzed: list[FrameCandidate] = []
    small_by_path: dict[str, np.ndarray] = {}
    for candidate in candidates:
        try:
            image = imread_unicode(candidate.path)
            if image is None:
                continue
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            h, w = gray.shape[:2]
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            brightness = float(gray.mean())
            edge_density = float((cv2.Canny(gray, 60, 160) > 0).mean())
            candidate.sharpness = round(sharpness, 2)
            candidate.brightness = round(brightness, 2)
            candidate.edge_density = round(edge_density, 5)
            if w < 320 or h < 180:
                candidate.kept = False
                candidate.prefilter_reason = "分辨率过低"
            elif sharpness < 60:
                candidate.kept = False
                candidate.prefilter_reason = f"拉普拉斯清晰度 {sharpness:.1f} < 60"
            elif (brightness < 22 or brightness > 245) and edge_density < 0.006:
                candidate.kept = False
                candidate.prefilter_reason = f"接近纯黑/纯白且几乎没有版面内容（亮度 {brightness:.1f}，边缘密度 {edge_density:.4f}）"
            else:
                small_by_path[candidate.path] = cv2.resize(gray, (64, 64)).astype(np.float32)
            analyzed.append(candidate)
        except Exception:
            continue

    survivors = [c for c in analyzed if c.kept]
    # OCR every surviving frame: text is the only trustworthy duplicate signal, so
    # the text must exist before the dedupe decision is made.
    if ocr and ocr.available:
        for candidate in survivors:
            try:
                features = analyze_frame(candidate.path, ocr=ocr, run_ocr=True)
                candidate.edge_density = features.edge_density
                candidate.face_ratio = features.face_ratio
                candidate.ocr_text = features.ocr_text
                candidate.ocr_confidence = features.ocr_confidence
            except Exception:
                continue

    kept: list[dict[str, Any]] = []
    for candidate in survivors:
        small = small_by_path.get(candidate.path)
        if small is None:
            continue
        match = _duplicate_match(candidate, small, kept)
        if match is None:
            candidate.kept = True
            candidate.duplicate_of = None
            kept.append({"path": candidate.path, "small": small, "ocr_text": candidate.ocr_text})
            continue
        prev, reason = match
        candidate.kept = False
        candidate.duplicate_of = str(prev["path"])
        candidate.prefilter_reason = reason
    return analyzed


def extract_retry_frames(video_path: str | Path, t: float, work_dir: str | Path, settings: Settings, radius: float = 3.0) -> list[FrameCandidate]:
    out_dir = Path(work_dir) / f"retry_{int(t * 1000):09d}"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    start = max(0.0, t - radius)
    duration = radius * 2
    args = [
        "-hide_banner", "-y", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
        "-i", str(video_path), "-vf", "fps=1", "-frames:v", "5", "-q:v", "2",
        str(out_dir / "retry_%03d.jpg"),
    ]
    if ffmpeg_available(settings):
        run_command(ffmpeg_cmd(settings, *args), timeout=120)
    paths = sorted(out_dir.glob("retry_*.jpg"))
    if not paths:
        return _extract_cv2_retry(video_path, out_dir, start, duration)
    frames = []
    for idx, path in enumerate(paths):
        try:
            gray = imread_unicode(path, cv2.IMREAD_GRAYSCALE)
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var()) if gray is not None else 0.0
        except Exception:
            sharpness = 0.0
        frames.append(FrameCandidate(path=str(path), t=start + idx, source="retry", sharpness=round(sharpness, 2)))
    return frames


def _extract_cv2(video_path: str | Path, out_dir: Path, duration: float, interval: float = 5.0) -> list[FrameCandidate]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if duration <= 0:
        duration = total / fps if fps > 0 else 0
    step = max(1, int(fps * interval))
    frames: list[FrameCandidate] = []
    idx = 0
    saved = 0
    while True:
        ok, image = cap.read()
        if not ok or image is None:
            break
        if idx % step == 0:
            t = idx / fps if fps > 0 else saved * interval
            path = out_dir / f"cv2_{saved:05d}.jpg"
            imwrite_unicode(path, image, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            frames.append(FrameCandidate(path=str(path), t=t, source="cv2_sample"))
            saved += 1
        idx += 1
        if total and idx >= total:
            break
    cap.release()
    return frames


def _extract_cv2_retry(video_path: str | Path, out_dir: Path, start: float, duration: float) -> list[FrameCandidate]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    frames: list[FrameCandidate] = []
    for idx in range(min(5, max(1, int(duration)))):
        t = start + idx
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, image = cap.read()
        if not ok or image is None:
            continue
        path = out_dir / f"retry_{idx:03d}.jpg"
        imwrite_unicode(path, image, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        frames.append(FrameCandidate(path=str(path), t=t, source="retry_cv2", sharpness=round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2)))
    cap.release()
    return frames


def save_scanner_outputs(work_dir: str | Path, video_info: dict[str, Any], cues: list[SubtitleCue], sections: list[SectionSpec], frames: list[FrameCandidate], subtitle_meta: dict[str, Any]) -> None:
    work_dir = Path(work_dir)
    atomic_write_json(work_dir / "subtitle.json", {"meta": subtitle_meta, "cues": [c.to_dict() for c in cues]})
    atomic_write_json(work_dir / "sections.json", [s.to_dict() for s in sections])
    atomic_write_json(work_dir / "frames.json", [f.to_dict() for f in frames])
    atomic_write_json(work_dir / "source.json", video_info)
