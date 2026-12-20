from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _float(value: str | None, default: float) -> float:
    try:
        return float(value) if value not in (None, "") else default
    except ValueError:
        return default


def _int(value: str | None, default: int) -> int:
    try:
        return int(value) if value not in (None, "") else default
    except ValueError:
        return default


def _default_bridge_base() -> str:
    explicit = os.environ.get("CLASSMATE_LLM_BASE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    server = os.environ.get("CSGCLAW_BASE_URL", "").strip()
    if not server:
        return ""
    agent_id = os.environ.get("CLASSMATE_BRIDGE_AGENT_ID", "agent-manager").strip() or "agent-manager"
    return f"{server.rstrip('/')}/api/v1/agents/{agent_id}/llm"


def _term_fixes(value: str | None) -> dict[str, str]:
    fixes: dict[str, str] = {}
    for chunk in (value or "").replace("，", ",").replace("；", ",").replace(";", ",").split(","):
        if "=" not in chunk:
            continue
        wrong, right = (part.strip() for part in chunk.split("=", 1))
        if wrong and right and wrong != right:
            fixes[wrong] = right
    return fixes


def _resolve_executable(explicit: str | None, command: str, module: str | None = None) -> str | list[str]:
    if explicit and explicit.strip():
        return explicit.strip()
    found = shutil.which(command)
    if found:
        return found
    if module:
        return [sys.executable, "-m", module]
    return command


@dataclass(slots=True)
class Settings:
    root: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    llm_base_url: str = ""
    llm_api_key: str = ""
    text_model: str = "deepseek-v4.1-flash-1017"
    # Explicit transcript/name corrections, e.g. "丰丰=枫枫".  Kept in config
    # rather than hard-coded so another course can use a different glossary.
    term_fixes: dict[str, str] = field(default_factory=dict)
    # Corrections that only make sense in the transcript, not in the final prose.
    # Example: ASR writes "strat" for "struct"; replacing it in a note is safe,
    # but a course may want to keep the original wording in a quote.
    asr_term_fixes: dict[str, str] = field(default_factory=dict)
    # Vision may live on a different OpenAI-compatible endpoint than the text model.
    # Empty values fall back to llm_base_url / llm_api_key.
    vision_base_url: str = ""
    vision_api_key: str = ""
    vision_model: str = ""
    enable_vision: bool = False
    enable_ocr: bool = True
    enable_llm_ocr_review: bool = True
    profile_url: str = "http://127.0.0.1:8090"
    ffmpeg: str | list[str] = "ffmpeg"
    ytdlp: str | list[str] = "yt-dlp"
    whisper_model: str = "large-v3-turbo"
    # Optional smaller model for short desktop voice questions; empty reuses whisper_model.
    voice_model: str = ""
    whisper_beam_size: int = 1
    # "auto" lets Whisper detect the spoken language. Forcing zh on an English
    # lecture made Whisper translate the whole thing into Chinese, including a
    # hallucinated opening; forcing en on a Chinese lecture loses the terms.
    asr_language: str = "auto"
    # auto uses CUDA when CTranslate2 sees a GPU and falls back to CPU on load
    # or transcribe failure. Explicit cpu is the escape hatch for driver issues.
    asr_device: str = "auto"
    asr_compute_type: str = "auto"
    # A small local worker keeps the Whisper model loaded across CLI processes.
    # Without it every run pays the 10-12s model load again. Disable only for a
    # machine where a long-lived child process is unacceptable.
    asr_worker_enabled: bool = True
    asr_worker_port: int = 8766
    # While recording, decode a throttled partial slice for the card preview.
    # Off by default: the preview and final transcription share the one worker,
    # so a preview decode can queue the final question. Turn it on only on a
    # machine that has spare decode headroom (CLASSMATE_VOICE_PREVIEW=true).
    voice_preview_enabled: bool = False
    # Local-only HTTP boundary used by the player bridge and the next frontend.
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    # Domain words fed to whisper as an initial prompt. ASR turned 递归法 into
    # 复讯法 on a real lecture and the note then explained the wrong concept;
    # priming the decoder is the cheapest fix that exists.
    whisper_hotwords: str = "Go语言，goroutine，channel，slice，map，defer，递归，闭包，接口，结构体，struct，string，指针，并发，数组，切片，循环，函数，JSON，omitempty，枫枫"
    request_timeout: float = 120.0
    curator_timeout: float = 90.0
    # Writing a note from a transcript is structure extraction, not reasoning.
    # With thinking enabled this model spent 121s before the first token; disabled,
    # 2.4s. Same output length. On by default, opt out with
    # CLASSMATE_DISABLE_THINKING=false if a task genuinely needs reasoning.
    disable_thinking: bool = True
    teacher_max_tokens: int = 5000
    critic_max_tokens: int = 2500
    section_target_seconds: int = 150
    max_section_seconds: int = 240
    max_retry_ratio: float = 0.2
    compact_note_mode: bool = True
    compact_note_max_seconds: int = 1800
    compact_note_max_repairs: int = 1
    # Which document the pipeline is writing: course | meeting | training.
    # The system prompt, required sections and size floor all come from here,
    # so a training session no longer has to be squeezed into "one section per
    # technique plus traps plus an exercise".
    note_scenario: str = "course"
    # Video frames are off by default. Measured on a real lecture: 3 frames cost
    # 7 minutes and produced two hand-written board shots that carried nothing the
    # transcript did not already say. Figures are rendered from the note itself
    # instead, which is faster, cheaper and legible.
    capture_frames: bool = False
    render_figures: bool = True
    # Run small, self-contained Go examples to put their real stdout into the
    # note. Unsafe imports and long-running programs are skipped by the runner.
    execute_code: bool = True
    allow_unreviewed_images: bool = False
    background_runs: bool = True
    # Housekeeping. Notes are never deleted; only rebuildable intermediates
    # (candidate frames, downloads, temp clips, old logs) are removed.
    auto_cleanup: bool = True
    keep_recent_runs: int = 3
    cleanup_max_age_days: float = 14.0
    # List price in CNY per million tokens, used only to turn provider-reported
    # usage into a cost estimate in report.json. Defaults match Ark's Doubao
    # Seed 2.1 pro card; override when you switch models.
    price_input_per_million: float = 6.0
    price_output_per_million: float = 30.0
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls, env_file: str | Path | None = None, overrides: dict[str, Any] | None = None) -> "Settings":
        dotenv_path = Path(env_file) if env_file else PROJECT_ROOT / ".env"
        if dotenv_path.exists():
            load_dotenv(dotenv_path=dotenv_path, override=False)
        else:
            load_dotenv(override=False)

        root = Path(os.environ.get("CLASSMATE_HOME", str(PROJECT_ROOT))).resolve()
        data_dir = Path(os.environ.get("CLASSMATE_DATA_DIR", str(root / "data"))).resolve()
        ffmpeg = _resolve_executable(os.environ.get("CLASSMATE_FFMPEG"), "ffmpeg")
        if ffmpeg == "ffmpeg":
            try:
                import imageio_ffmpeg

                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                pass
        settings = cls(
            root=root,
            data_dir=data_dir,
            llm_base_url=_default_bridge_base(),
            llm_api_key=os.environ.get("CLASSMATE_LLM_API_KEY", "") or os.environ.get("OPENAI_API_KEY", ""),
            text_model=os.environ.get("CLASSMATE_TEXT_MODEL", "deepseek-v4.1-flash-1017"),
            term_fixes=_term_fixes(os.environ.get("CLASSMATE_TERM_FIXES", "")),
            asr_term_fixes=_term_fixes(os.environ.get("CLASSMATE_ASR_TERM_FIXES", "")),
            vision_base_url=(os.environ.get("CLASSMATE_VISION_BASE_URL", "") or "").strip().rstrip("/"),
            vision_api_key=(os.environ.get("CLASSMATE_VISION_API_KEY", "") or "").strip(),
            vision_model=os.environ.get("CLASSMATE_VISION_MODEL", ""),
            enable_vision=_bool(os.environ.get("CLASSMATE_ENABLE_VISION"), False),
            enable_ocr=_bool(os.environ.get("CLASSMATE_ENABLE_OCR"), True),
            enable_llm_ocr_review=_bool(os.environ.get("CLASSMATE_ENABLE_LLM_OCR_REVIEW"), True),
            profile_url=os.environ.get("CLASSMATE_PROFILE_URL", "http://127.0.0.1:8090").rstrip("/"),
            ffmpeg=ffmpeg,
            ytdlp=_resolve_executable(os.environ.get("CLASSMATE_YTDLP"), "yt-dlp", "yt_dlp"),
            whisper_model=os.environ.get("CLASSMATE_WHISPER_MODEL", "large-v3-turbo"),
            voice_model=os.environ.get("CLASSMATE_VOICE_MODEL", "").strip(),
            asr_language=os.environ.get("CLASSMATE_ASR_LANGUAGE", "auto"),
            asr_device=os.environ.get("CLASSMATE_ASR_DEVICE", "auto"),
            asr_compute_type=os.environ.get("CLASSMATE_ASR_COMPUTE_TYPE", "auto"),
            asr_worker_enabled=_bool(os.environ.get("CLASSMATE_ASR_WORKER"), True),
            asr_worker_port=_int(os.environ.get("CLASSMATE_ASR_WORKER_PORT"), 8766),
            voice_preview_enabled=_bool(os.environ.get("CLASSMATE_VOICE_PREVIEW"), False),
            api_host=os.environ.get("CLASSMATE_API_HOST", "127.0.0.1").strip() or "127.0.0.1",
            api_port=_int(os.environ.get("CLASSMATE_API_PORT"), 8765),
            whisper_hotwords=os.environ.get(
                "CLASSMATE_WHISPER_HOTWORDS",
                # slots=True turns the class attribute into a descriptor, so the
                # default has to be written out here instead of read off Settings.
                "Go语言，goroutine，channel，slice，map，defer，递归，闭包，接口，结构体，struct，string，指针，并发，数组，切片，循环，函数，JSON，omitempty，枫枫",
            ),
            whisper_beam_size=_int(os.environ.get("CLASSMATE_WHISPER_BEAM_SIZE"), 1),
            request_timeout=_float(os.environ.get("CLASSMATE_REQUEST_TIMEOUT"), 120.0),
            curator_timeout=_float(os.environ.get("CLASSMATE_CURATOR_TIMEOUT"), 90.0),
            disable_thinking=_bool(os.environ.get("CLASSMATE_DISABLE_THINKING"), True),
            teacher_max_tokens=_int(os.environ.get("CLASSMATE_TEACHER_MAX_TOKENS"), 5000),
            critic_max_tokens=_int(os.environ.get("CLASSMATE_CRITIC_MAX_TOKENS"), 2500),
            section_target_seconds=_int(os.environ.get("CLASSMATE_SECTION_TARGET_SECONDS"), 150),
            max_section_seconds=_int(os.environ.get("CLASSMATE_MAX_SECTION_SECONDS"), 240),
            max_retry_ratio=_float(os.environ.get("CLASSMATE_MAX_RETRY_RATIO"), 0.2),
            compact_note_mode=_bool(os.environ.get("CLASSMATE_COMPACT_NOTE_MODE"), True),
            compact_note_max_seconds=_int(os.environ.get("CLASSMATE_COMPACT_NOTE_MAX_SECONDS"), 1800),
            compact_note_max_repairs=_int(os.environ.get("CLASSMATE_COMPACT_NOTE_MAX_REPAIRS"), 1),
            note_scenario=os.environ.get("CLASSMATE_NOTE_SCENARIO", "course").strip() or "course",
            capture_frames=_bool(os.environ.get("CLASSMATE_CAPTURE_FRAMES"), False),
            render_figures=_bool(os.environ.get("CLASSMATE_RENDER_FIGURES"), True),
            execute_code=_bool(os.environ.get("CLASSMATE_EXECUTE_CODE"), True),
            allow_unreviewed_images=_bool(os.environ.get("CLASSMATE_ALLOW_UNREVIEWED_IMAGES"), False),
            background_runs=_bool(os.environ.get("CLASSMATE_BACKGROUND_RUNS"), True),
            auto_cleanup=_bool(os.environ.get("CLASSMATE_AUTO_CLEANUP"), True),
            keep_recent_runs=_int(os.environ.get("CLASSMATE_KEEP_RECENT_RUNS"), 3),
            cleanup_max_age_days=_float(os.environ.get("CLASSMATE_CLEANUP_MAX_AGE_DAYS"), 14.0),
            price_input_per_million=_float(os.environ.get("CLASSMATE_PRICE_INPUT"), 6.0),
            price_output_per_million=_float(os.environ.get("CLASSMATE_PRICE_OUTPUT"), 30.0),
        )
        if overrides:
            for key, value in overrides.items():
                if hasattr(settings, key) and value is not None:
                    setattr(settings, key, value)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        return settings

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key)

    @property
    def vision_base(self) -> str:
        return (self.vision_base_url or self.llm_base_url or "").rstrip("/")

    @property
    def vision_key(self) -> str:
        return self.vision_api_key or self.llm_api_key or ""

    @property
    def vision_configured(self) -> bool:
        return bool(self.enable_vision and self.vision_model and self.vision_base and self.vision_key)

    @property
    def vision_shared_with_text(self) -> bool:
        """True when vision reuses the text endpoint, so one provider covers both."""
        return bool(self.vision_base and self.vision_base == self.llm_base_url.rstrip("/") and self.vision_key == self.llm_api_key)

    def public_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "data_dir": str(self.data_dir),
            "llm_base_url": self.llm_base_url,
            "llm_configured": self.llm_configured,
            "text_model": self.text_model,
            "vision_configured": self.vision_configured,
            "vision_model": self.vision_model if self.vision_configured else "",
            "vision_base_url": self.vision_base if self.vision_configured else "",
            "vision_shared_with_text": self.vision_shared_with_text if self.vision_configured else False,
            "ocr_enabled": self.enable_ocr,
            "asr_language": self.asr_language,
            "voice_model": self.voice_model or self.whisper_model,
            "note_scenario": self.note_scenario,
            "asr_device": self.asr_device,
            "asr_compute_type": self.asr_compute_type,
            "asr_worker_enabled": self.asr_worker_enabled,
            "asr_worker_port": self.asr_worker_port,
            "api_host": self.api_host,
            "api_port": self.api_port,
            "profile_url": self.profile_url,
            "ffmpeg": self.ffmpeg if isinstance(self.ffmpeg, str) else " ".join(self.ffmpeg),
            "auto_cleanup": self.auto_cleanup,
            "keep_recent_runs": self.keep_recent_runs,
        }
