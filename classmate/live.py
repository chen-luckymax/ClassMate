"""Listen to whatever the computer is playing, transcribe it, and write notes.

This is the answer to "don't make me paste a link". No download, no video file,
no waiting for the whole lecture: audio comes from the system's own loopback
device — the exact stream going to the speakers.

Why soundcard and not pyaudiowpatch: on this machine pyaudiowpatch opens the
WASAPI loopback stream successfully and then blocks forever on read, producing
zero samples even while audio is playing. soundcard uses a different path and
returns real frames. The choice is empirical, not stylistic.

Design decisions:
- Capture system loopback, never the microphone: a lecture played in a browser
  reaches loopback cleanly and a microphone badly.
- Only the last N seconds of audio live in memory. Text is kept, audio is dropped,
  so a three-hour lecture stays flat in RAM.
- Nothing is uploaded. Audio never leaves the machine; only text goes to the model.
- A visible line prints for every chunk. Silent recording is not a feature.
- A `STOP` file is the UI's way to stop gracefully: the loop checks it once per
  second, finishes the current chunk, then stops. Its content picks what happens
  next: `note` (default) also writes the note; `stop` only stops and keeps the
  chunks so the note can be built later with ``classmate live-note``.
  Killing the process would lose the last chunk and skip note generation.

CLI:  python -m classmate live --subject Go --chunk 120
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .utils import apply_term_fixes, atomic_write_json
from .patches import PATCH_MARKER, append_patch, append_patch_to_note, refresh_docx


SAMPLE_RATE = 16000


@dataclass
class LiveConfig:
    chunk_seconds: float = 90.0
    keep_tail_seconds: float = 5.0
    sample_rate: int = SAMPLE_RATE


@dataclass
class LiveState:
    started_at: str = ""
    chunks: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""
    # running -> stopped | error. The UI reads this instead of guessing from a pid.
    status: str = "running"
    finished_at: str = ""
    note: str = ""
    # False when the student pressed "stop only": chunks stay on disk, no note yet.
    build_note: bool = True


def stop_requested(stop_file: str | Path | None) -> bool:
    """A file, not a signal: Windows subprocess signals are unreliable here."""
    return bool(stop_file) and Path(stop_file).exists()


def stop_mode(stop_file: str | Path | None) -> str:
    """What the STOP file asks for: ``"stop"`` (stop only) or ``"note"`` (stop and write note).

    An empty or legacy STOP file means "note", matching the old behaviour.
    """
    if not stop_file:
        return ""
    path = Path(stop_file)
    if not path.exists():
        return ""
    try:
        text = path.read_text(encoding="utf-8").strip().lower()
    except OSError:
        return "note"
    return "stop" if text == "stop" else "note"


def list_loopback_devices() -> list[dict[str, Any]]:
    """Every loopback device soundcard can see, default speaker first."""
    import soundcard as sc

    out: list[dict[str, Any]] = []
    try:
        default_name = sc.default_speaker().name
    except Exception:
        default_name = ""
    for mic in sc.all_microphones(include_loopback=True):
        if not getattr(mic, "isloopback", False):
            continue
        out.append({"name": mic.name, "default": mic.name == default_name})
    out.sort(key=lambda d: (not d["default"], d["name"]))
    return out


def open_loopback(name: str | None = None):
    """Return a recorder for the speaker's loopback stream.

    get_microphone(name, include_loopback=True) is not usable here: a speaker named
    耳机 (N8) and its loopback twin share the exact same name, and the lookup returns
    the plain microphone first. Recording that gives room tone at -80dB while the
    lecture plays at -20dB — which looks exactly like "the lecture is silent".
    So filter on isloopback explicitly and never rely on name alone.
    """
    import soundcard as sc

    target = name or sc.default_speaker().name
    loops = [m for m in sc.all_microphones(include_loopback=True) if getattr(m, "isloopback", False)]
    if not loops:
        raise RuntimeError("没有可用的系统音频环回设备。")
    chosen = next((m for m in loops if m.name == target), loops[0])
    return chosen.recorder(samplerate=SAMPLE_RATE, channels=1)


def _rms(data: np.ndarray) -> float:
    if data.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.asarray(data, dtype=np.float64) ** 2)))


def transcribe_chunk(model, data: np.ndarray, sample_rate: int = SAMPLE_RATE, hotwords: str = "") -> str:
    """Whisper wants float32 in [-1, 1]; soundcard already gives us that."""
    audio = np.asarray(data, dtype=np.float32).reshape(-1)
    if audio.size == 0:
        return ""
    segments, _ = model.transcribe(
        audio,
        vad_filter=True,
        language="zh",
        beam_size=1,
        best_of=1,
        without_timestamps=True,
        condition_on_previous_text=False,
        initial_prompt=hotwords.strip() or None,
    )
    return " ".join(seg.text.strip() for seg in segments if seg.text.strip())


def chunk_files(out_dir: str | Path) -> list[Path]:
    """Chunk files are zero-padded, so name order is lecture order."""
    return sorted(Path(out_dir).glob("chunk_*.txt"), key=lambda p: p.name)


def collect_chunks(out_dir: str | Path) -> str:
    """Join every finished chunk in order."""
    parts: list[str] = []
    for path in chunk_files(out_dir):
        text = path.read_text(encoding="utf-8").strip()
        if text:
            parts.append(text)
    return "\n".join(parts)


def _read_state(out_dir: Path) -> dict[str, Any]:
    path = out_dir / "live_state.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def transcript_seconds(out_dir: Path) -> float:
    state = _read_state(out_dir)
    total = 0.0
    for chunk in state.get("chunks", []) or []:
        try:
            total += float(chunk.get("seconds", 0) or 0)
        except (TypeError, ValueError):
            continue
    return total


def _write_state(out_dir: Path, state: LiveState) -> None:
    atomic_write_json(out_dir / "live_state.json", state.__dict__)


def _fail_state(out_dir: Path, state: LiveState, message: str) -> LiveState:
    """Record a terminal failure once and hand the same state back to the caller.

    Every dependency check in ``run_live`` used to repeat the same four lines;
    one missed ``finished_at`` was enough to make the UI show a run still going.
    """
    state.error = message
    state.status = "error"
    state.finished_at = datetime.now().isoformat(timespec="seconds")
    _write_state(out_dir, state)
    return state


def _load_asr_model(settings):
    """Load the first Whisper device that works; keep every attempt in the error."""
    from .scanner import _add_nvidia_dll_dirs, _asr_candidates, _load_whisper_model

    _add_nvidia_dll_dirs()
    model = None
    load_errors: list[str] = []
    for device, compute_type in _asr_candidates(settings):
        try:
            model = _load_whisper_model(settings, device, compute_type)
            break
        except Exception as exc:
            load_errors.append(f"{device}/{compute_type}: {type(exc).__name__}: {exc}")
    if model is None:
        raise RuntimeError("；".join(load_errors) or "没有可用的 Whisper 设备")
    return model


def _load_learner(settings) -> dict[str, Any]:
    """The live path used to hard-code learner={} — a listener got a note written
    for a beginner who had never seen the language."""
    try:
        from .profile import ProfileStore

        return ProfileStore(settings).get()
    except Exception:
        return {}


def _load_style_context(settings, learner: dict[str, Any], hint: str = "") -> str:
    try:
        from .archive import Archive, teaching_context

        with Archive(settings) as archive:
            return teaching_context(archive, learner, (hint,) if hint else ())
    except Exception:
        return ""


def build_note(
    *,
    out_dir: Path,
    settings,
    subject: str = "Go",
    title: str = "",
    client: Any = None,
    export_docx: bool = True,
    learner: dict[str, Any] | None = None,
    style_context: str | None = None,
) -> dict[str, Any]:
    """Turn the collected transcript into the same note the link path produces.

    Same prompt family, same quality gate, same Word export. The only difference
    is where the words came from, so the output should not read like a different
    product. `client` and `export_docx` exist so a test can run without a model
    or python-docx installed.
    """
    from .figures import render_note_figures
    from .llm import OpenAICompatibleClient
    from .prompts import plain_note_user_prompt
    from .scenarios import scenario_for
    from .teacher import normalize_compact_note
    from .utils import atomic_write_text

    if learner is None:
        learner = _load_learner(settings)
    if style_context is None:
        style_context = _load_style_context(settings, learner, subject)
    scenario = scenario_for(settings)
    if not scenario.uses_learner:
        style_context = ""

    transcript = collect_chunks(out_dir)
    if len(transcript) < 200:
        return {"ok": False, "error": f"转写内容太少（{len(transcript)} 字），先确认声音抓到了再出笔记。"}

    owns_client = client is None
    if client is None:
        client = OpenAICompatibleClient(settings)
    try:
        seconds = transcript_seconds(out_dir)
        if seconds > 0:
            duration_label = f"约 {max(1, int(round(seconds / 60)))} 分钟"
        else:
            duration_label = f"约 {max(1, len(transcript) // 250)} 分钟"
        header = subject.strip() or "旁听课"
        if title.strip():
            header = f"{header}（{title.strip()}）"
        system = scenario.system_prompt.replace("{这节课在讲什么}", header)
        text = client.chat(
            [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": plain_note_user_prompt(
                        video_title=header,
                        transcript=transcript,
                        duration_label=duration_label,
                        learner=learner if scenario.uses_learner else None,
                        style_context=style_context or "",
                        closing_line=scenario.closing_line,
                    ),
                },
            ],
            model=settings.text_model,
            max_tokens=max(4096, int(settings.teacher_max_tokens)),
            temperature=0.2,
            timeout=max(float(settings.request_timeout), 180.0),
            retries=1,
        )
        note, note_title = normalize_compact_note(text, header, [])
        patches_path = out_dir / "patches.md"
        if patches_path.exists():
            patches = patches_path.read_text(encoding="utf-8").strip()
            if patches and PATCH_MARKER not in note:
                note = note.rstrip() + f"\n\n---\n\n{PATCH_MARKER}\n\n{patches}\n"

        note_path = out_dir / "note.md"
        atomic_write_text(note_path, note)

        figures: list[Path] = []
        if getattr(settings, "render_figures", False):
            try:
                figures = render_note_figures(note_path, out_dir)
            except Exception as exc:
                print(f"[live] 代码图渲染失败：{exc}")

        docx_path = None
        if export_docx:
            try:
                from .docx_export import note_to_docx

                docx_path = note_to_docx(note_path, out_dir / "note.docx")
            except Exception as exc:
                print(f"[live] Word 导出失败：{exc}")

        return {
            "ok": True,
            "chars": len(note),
            "title": note_title,
            "note": str(note_path),
            "docx": str(docx_path) if docx_path else "",
            "figures": [p.name for p in figures],
            "cost_cny": round(float(getattr(client, "spent_cny", 0.0) or 0.0), 4),
        }
    finally:
        if owns_client:
            try:
                client.close()
            except Exception:
                pass


def _append_patch_file(out_dir: Path, answer: str, question: str) -> Path:
    """Backwards-compatible wrapper; the shared implementation lives in patches.py."""
    return append_patch(out_dir, answer, question, source="旁听")


def _append_patch_to_note(out_dir: Path, answer: str, question: str) -> Path | None:
    return append_patch_to_note(out_dir, answer, question, source="旁听")


def explain_last(
    *,
    out_dir: Path,
    settings,
    question: str = "",
    subject: str = "",
    client: Any = None,
    tail_chunks: int = 3,
) -> dict[str, Any]:
    """One press of "don't get it": explain the last few minutes, save a patch."""
    from .llm import OpenAICompatibleClient
    from .prompts import LIVE_HELP_SYSTEM, live_help_user_prompt

    chunks = chunk_files(out_dir)[-max(1, int(tail_chunks)):]
    recent = "\n".join(path.read_text(encoding="utf-8").strip() for path in chunks).strip()
    if len(recent) < 20:
        return {"ok": False, "error": "还没有转写内容，等这一段听完再按。"}

    owns_client = client is None
    if client is None:
        client = OpenAICompatibleClient(settings)
    try:
        answer = client.chat(
            [
                {"role": "system", "content": LIVE_HELP_SYSTEM},
                {
                    "role": "user",
                    "content": live_help_user_prompt(
                        subject=subject,
                        recent_transcript=recent,
                        question=question,
                    ),
                },
            ],
            model=settings.text_model,
            max_tokens=900,
            temperature=0.2,
            timeout=60,
            retries=1,
        )
    finally:
        if owns_client:
            try:
                client.close()
            except Exception:
                pass

    patch_path = _append_patch_file(out_dir, answer, question)
    note_path = _append_patch_to_note(out_dir, answer, question)
    refresh_docx(note_path)

    return {
        "ok": True,
        "answer": answer,
        "patch": str(patch_path),
        "note": str(note_path) if note_path else "",
    }


def run_live(
    *,
    chunk_seconds: float = 90.0,
    subject: str = "Go",
    out_dir: Path,
    settings,
    device_name: str | None = None,
    on_chunk: Callable[[int, str, Path], None] | None = None,
    max_chunks: int | None = None,
    stop_file: str | Path | None = None,
) -> LiveState:
    """Listen, transcribe, checkpoint. Returns when stopped or max_chunks reached."""
    cfg = LiveConfig(chunk_seconds=chunk_seconds)
    state = LiveState(started_at=datetime.now().isoformat(timespec="seconds"))
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_state(out_dir, state)

    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        return _fail_state(
            out_dir,
            state,
            "缺少 faster-whisper，无法本地转写。安装："
            r".venv\Scripts\python.exe -m pip install faster-whisper"
            f"（{type(exc).__name__}: {exc}）",
        )

    try:
        import soundcard  # noqa: F401
    except Exception:
        return _fail_state(out_dir, state, "缺少 soundcard，无法抓取系统声音。pip install soundcard")

    try:
        model = _load_asr_model(settings)
    except Exception as exc:
        return _fail_state(out_dir, state, f"加载本地转写模型失败：{type(exc).__name__}: {exc}")

    per_read = SAMPLE_RATE  # one second per read keeps stop responsive
    target = int(cfg.sample_rate * cfg.chunk_seconds)
    buffer: list[np.ndarray] = []
    collected = 0
    index = 0
    quiet_seconds = 0

    print(f"[live] 正在听系统声音（{device_name or '默认扬声器'}），每 {int(chunk_seconds)} 秒出一节。Ctrl+C 停止。")
    try:
        with open_loopback(device_name) as recorder:
            while True:
                if stop_requested(stop_file):
                    state.status = "stopped"
                    state.build_note = stop_mode(stop_file) != "stop"
                    print("[live] 收到停止信号，处理完当前段就收尾。")
                    break
                data = recorder.record(numframes=per_read)
                buffer.append(np.asarray(data, dtype=np.float32).reshape(-1))
                collected += per_read

                # One read is one second, so quiet_reads is a count of seconds.
                quiet_seconds = quiet_seconds + 1 if _rms(np.concatenate(buffer[-2:])) < 0.003 else 0

                if collected < target:
                    continue

                if stop_requested(stop_file):
                    state.status = "stopped"
                    state.build_note = stop_mode(stop_file) != "stop"
                    break

                samples = np.concatenate(buffer)
                tail = int(cfg.sample_rate * cfg.keep_tail_seconds)
                buffer = [samples[-tail:]] if tail else []
                collected = len(buffer[0]) if buffer else 0

                # Nothing but room tone for the whole chunk: the lecture is paused.
                if quiet_seconds >= cfg.chunk_seconds * 0.9:
                    print("[live] 这一段几乎无声（可能暂停了），跳过。")
                    quiet_seconds = 0
                    continue

                text = transcribe_chunk(model, samples, hotwords=settings.whisper_hotwords)
                text = apply_term_fixes(text, getattr(settings, "asr_term_fixes", {}))
                if not text.strip():
                    print("[live] 这一段没识别出文字，跳过。")
                    continue

                index += 1
                stamp = datetime.now().strftime("%H%M%S")
                path = out_dir / f"chunk_{index:02d}_{stamp}.txt"
                path.write_text(text, encoding="utf-8")
                state.chunks.append(
                    {
                        "index": index,
                        "seconds": round(len(samples) / cfg.sample_rate, 1),
                        "chars": len(text),
                        "at": datetime.now().isoformat(timespec="seconds"),
                        "subject": subject,
                    }
                )
                _write_state(out_dir, state)
                print(f"[live] 第 {index} 节完成：{len(text)} 字 → {path.name}")
                if on_chunk:
                    on_chunk(index, text, path)
                if max_chunks and index >= max_chunks:
                    state.status = "stopped"
                    break
    except KeyboardInterrupt:
        state.status = "stopped"
        print("\n[live] 手动停止。已完成的段落都已落盘。")
    except Exception as exc:
        state.status = "error"
        state.error = f"{type(exc).__name__}: {exc}"
        print(f"[live] 中断：{state.error}")
    finally:
        state.finished_at = datetime.now().isoformat(timespec="seconds")
        _write_state(out_dir, state)
    return state
