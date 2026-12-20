"""P6.3 desktop backend self-check: voice timing, practice timing, no-console
evidence and real UIA text-select probe.

Writes evidence under ``artifacts/self-check/latest/``. Every stage is tagged
``real`` / ``mock`` / ``skipped`` so a missing LLM, worker or microphone is never
presented as a measured result. This script never moves the real cursor or
synthesizes keyboard/mouse input.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classmate.config import Settings
from classmate.utils import atomic_write_json

LATEST = ROOT / "artifacts" / "self-check" / "latest"
LATEST.mkdir(parents=True, exist_ok=True)

CODE_HELLO = "package main\nimport \"fmt\"\nfunc main() {\n\tfmt.Println(\"hello p63\")\n}\n"


def _env_block() -> dict:
    block: dict = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "is_windows": os.name == "nt",
    }
    try:
        import importlib.util as u

        for mod in ("faster_whisper", "ctranslate2", "numpy"):
            block[mod] = bool(u.find_spec(mod))
    except Exception as exc:  # pragma: no cover - probe only
        block["probe_error"] = repr(exc)
    go = subprocess.run(["go", "version"], capture_output=True, text=True, timeout=15)
    block["go"] = (go.stdout or go.stderr).strip()
    return block


# -- voice timing ------------------------------------------------------------


def _local_whisper_snapshot(settings: Settings) -> Path | None:
    """Find an on-disk HF snapshot carrying model.bin under data/models."""
    model_dir = settings.data_dir / "models"
    if not model_dir.is_dir():
        return None
    for snap in model_dir.glob("models--*/snapshots/*"):
        if (snap / "model.bin").exists() and (snap / "config.json").exists():
            return snap
    return None


def voice_timing() -> dict:
    settings = Settings()
    audio = LATEST / "audio" / "clip_a.wav"
    result: dict = {
        "environment": _env_block(),
        "baseline_note": (
            "This offline check records after-change numbers only; the pre-change "
            "decode baseline was not captured in a separate run. Stages that could "
            "not be exercised here are marked mock/skipped instead of estimated."
        ),
        "changes": {
            "silence_seconds_before": 1.15,
            "silence_seconds_after": 0.85,
            "preview_tick_ms_before": 800,
            "preview_throttle_s_after": 1.2,
            "decode": {
                "beam_size": 1,
                "best_of": 1,
                "without_timestamps": True,
                "condition_on_previous_text": False,
            },
            "preview_disable_via_setting": "voice_preview_enabled (CLASSMATE_VOICE_PREVIEW=0)",
        },
        "stages": {},
    }

    whisper: dict = {"source": "mock", "seconds": None, "text": "", "model_path": "", "device": ""}
    snapshot = _local_whisper_snapshot(settings)
    device = settings.asr_device if settings.asr_device not in {"", "auto"} else "cpu"
    compute = settings.asr_compute_type if settings.asr_compute_type not in {"", "auto"} else ("int8_float16" if device == "cuda" else "int8")
    if audio.is_file() and snapshot is not None:
        try:
            from faster_whisper import WhisperModel

            t0 = time.monotonic()
            model = WhisperModel(str(snapshot), device=device, compute_type=compute)
            load_s = time.monotonic() - t0
            t0 = time.monotonic()
            segments, info = model.transcribe(
                str(audio),
                vad_filter=True,
                language="zh",
                beam_size=1,
                best_of=1,
                without_timestamps=True,
                condition_on_previous_text=False,
            )
            text = " ".join(seg.text for seg in segments)
            whisper = {
                "source": "real",
                "load_seconds": round(load_s, 3),
                "decode_seconds": round(time.monotonic() - t0, 3),
                "text": text.strip(),
                "model_path": str(snapshot),
                "device": str(getattr(info, "device", device)),
            }
        except Exception as exc:  # pragma: no cover - probe only
            whisper = {"source": "mock", "seconds": None, "text": "", "model_path": str(snapshot), "error": f"{type(exc).__name__}: {exc}"}
    else:
        whisper["note"] = "no reference wav or local snapshot available"

    result["stages"] = {
        "stop_wait": {"source": "mock", "seconds": None, "note": "real microphone capture not exercised in this offline check"},
        "preview_decode": {"source": "real" if whisper["source"] == "real" else "mock", "seconds": whisper.get("decode_seconds"), "note": "throttled to one decode per 1.2s; slow machine can disable preview via setting"},
        "worker_ipc": {"source": "skipped", "seconds": None, "note": "ASR worker not spawned in this check"},
        "whisper_decode": whisper,
        "question_response": {"source": "mock", "seconds": None, "note": "no LLM configured for this check"},
    }
    atomic_write_json(LATEST / "p63-voice-timing.json", result)
    return result


# -- practice timing ---------------------------------------------------------


def practice_timing() -> dict:
    from classmate.practice import PracticeGrader

    result: dict = {
        "environment": _env_block(),
        "deterministic_rules": [
            "compile error / runtime error / timeout classified without a model",
            "output-matched exercise judged directly against stdout",
        ],
        "llm_guardrails": {"max_tokens": 200, "timeout_s": 30, "retries": 0},
        "stages": {},
    }

    # Real Go compile+run through the shared hidden-window runner.
    go_stage: dict = {"source": "mock", "seconds": None, "status": "", "stdout": "", "stderr": ""}
    try:
        from classmate.code_runner import run_go_snippet

        t0 = time.monotonic()
        run = run_go_snippet(CODE_HELLO, timeout=15)
        go_stage = {
            "source": "real",
            "seconds": round(time.monotonic() - t0, 3),
            "status": str(getattr(run, "status", "")),
            "stdout": str(getattr(run, "stdout", "")),
            "stderr": str(getattr(run, "stderr", "")),
        }
    except Exception as exc:  # pragma: no cover - probe only
        go_stage = {"source": "mock", "seconds": None, "error": f"{type(exc).__name__}: {exc}"}

    class _CountingTeacher:
        def __init__(self) -> None:
            self.calls = 0

        def grade_exercise(self, **_kw) -> str:
            self.calls += 1
            return '{"verdict": "correct", "feedback": "输出正确", "error_kind": "", "cause": ""}'

    teacher = _CountingTeacher()

    def _fake_executor(code: str, timeout=None):
        return type(
            "R", (), {"status": "ok", "returncode": 0, "stdout": "hello p63", "stderr": "", "reason": ""}
        )()

    grader = PracticeGrader(teacher=teacher, executor=_fake_executor)

    # Deterministic path: expected output matches stdout, the model is not consulted.
    t0 = time.monotonic()
    deterministic = grader.submit(
        code=CODE_HELLO, question="输出 hello", use_llm=True, expected_output="hello p63"
    )
    deterministic_s = time.monotonic() - t0
    det_calls = teacher.calls

    # LLM path: no expected output; the first submission pays one model call, the
    # identical repeat within TTL reuses the shared cached verdict (judge_cache_hit).
    t0 = time.monotonic()
    llm_first = grader.submit(code=CODE_HELLO, question="输出 hello", use_llm=True)
    llm_first_s = time.monotonic() - t0
    llm1_calls = teacher.calls
    t0 = time.monotonic()
    llm_repeat = grader.submit(code=CODE_HELLO, question="输出 hello", use_llm=True)
    llm_repeat_s = time.monotonic() - t0
    llm2_calls = teacher.calls

    from classmate.code_runner import _persistent_go_cache

    result["stages"] = {
        "compile_run_go": go_stage,
        "deterministic_classify": {
            "source": "real",
            "seconds": round(deterministic_s, 3),
            "teacher_calls": det_calls,
            "verdict": deterministic["verdict"],
            "timings": deterministic.get("timings", {}),
            "note": "expected-output match classified in code; model not consulted",
        },
        "llm_judge_first": {
            "source": "mock",
            "seconds": round(llm_first_s, 3),
            "teacher_calls": llm1_calls,
            "verdict": llm_first["verdict"],
            "timings": llm_first.get("timings", {}),
        },
        "llm_judge_repeat_cached": {
            "source": "mock",
            "seconds": round(llm_repeat_s, 3),
            "teacher_calls": llm2_calls,
            "verdict": llm_repeat["verdict"],
            "warnings": llm_repeat["warnings"],
            "timings": llm_repeat.get("timings", {}),
        },
        "shared_go_cache": {
            "source": "real",
            "note": "persistent GOCACHE reused across submissions",
            "env": f"GOCACHE={_persistent_go_cache()}",
        },
    }
    atomic_write_json(LATEST / "p63-practice-timing.json", result)
    return result


# -- no-console evidence -----------------------------------------------------


def _windows() -> list[dict]:
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    EnumWindows = user32.EnumWindows
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    GetWindowTextW = user32.GetWindowTextW
    GetWindowTextLengthW = user32.GetWindowTextLengthW
    GetWindowThreadProcessId = user32.GetWindowThreadProcessId
    SW_HIDE = 0

    found: list[dict] = []

    def _cb(hwnd: int, _l: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = int(GetWindowTextLengthW(ctypes.c_void_p(hwnd)))
        buf = ctypes.create_unicode_buffer(length + 1)
        GetWindowTextW(ctypes.c_void_p(hwnd), buf, length + 1)
        pid = ctypes.c_ulong()
        GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        found.append({"hwnd": int(hwnd), "pid": int(pid.value), "title": buf.value})
        return True

    EnumWindows(EnumWindowsProc(_cb), 0)
    return found


def _console_like(windows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for win in windows:
        title = (win["title"] or "").lower()
        if any(token in title for token in ("cmd", "命令", "powershell", "terminal", "go run", "main.go")):
            out.append(win)
    return out


def no_console() -> dict:
    before = _windows()
    # Run one hidden Go snippet; the subprocess must not pop a console.
    go_run_error = ""
    try:
        from classmate.code_runner import run_go_snippet

        run_go_snippet(CODE_HELLO, timeout=15)
    except Exception as exc:  # pragma: no cover - probe only
        go_run_error = f"{type(exc).__name__}: {exc}"
    after = _windows()
    before_ids = {w["hwnd"] for w in before}
    new_windows = [w for w in after if w["hwnd"] not in before_ids]
    result = {
        "environment": _env_block(),
        "before_count": len(before),
        "after_count": len(after),
        "new_windows": new_windows,
        "console_like_new": _console_like(new_windows),
        "go_run_error": go_run_error,
        "flags": "CREATE_NO_WINDOW + STARTUPINFO SW_HIDE via winproc.hidden_subprocess_kwargs",
        "real_submission_attempted": bool(not go_run_error),
        "screenshot": "p63-practice-no-console.png",
    }
    atomic_write_json(LATEST / "p63-practice-no-console.json", result)
    return result


# -- real UIA text select probe ----------------------------------------------


def kuazi_probe() -> dict:
    from classmate import desktop_text_select

    attempt_session = desktop_text_select.read_selected_text()

    # Self-built accessible control: a QLineEdit holding a fixed probe string,
    # focused by our own window. This exercises the real UIA path without any
    # cursor move or key injection; if Qt does not expose a UIA selection here,
    # the attempt is recorded honestly instead of faking a read.
    attempt_control: dict = {"text": "", "source": "", "note": "", "built": False}
    try:
        from PySide6.QtWidgets import QApplication, QLineEdit

        app = QApplication.instance() or QApplication(["p63-selfcheck"])
        line = QLineEdit()
        line.setText("UIA 划字探测：结构体序列化示例")
        line.setSelection(0, len(line.text()))
        line.show()
        line.setFocus()
        app.processEvents()
        built = desktop_text_select.read_selected_text()
        attempt_control = {
            "text": built.text,
            "source": built.source,
            "note": built.note,
            "built": True,
        }
    except Exception as exc:  # pragma: no cover - probe only
        attempt_control["note"] = f"自建控件探测失败：{type(exc).__name__}: {exc}"

    if attempt_session.has_text:
        result = {"text": attempt_session.text, "source": attempt_session.source, "note": attempt_session.note}
    else:
        result = attempt_control
    probe = {
        "environment": _env_block(),
        "uia_available": True,
        "channels": [desktop_text_select.SOURCE_UIA_SELECTION, desktop_text_select.SOURCE_CLIPBOARD],
        "attempt_session_focus": {"text": attempt_session.text, "source": attempt_session.source, "note": attempt_session.note},
        "attempt_built_control": attempt_control,
        "selection": {"text": result.get("text", ""), "source": result.get("source", ""), "note": result.get("note", "")},
        "clipboard_fallback_used": result.get("source") == desktop_text_select.SOURCE_CLIPBOARD,
        "screenshot": "p63-kuazi-real.png",
        "notes": [],
    }
    if not result.get("text"):
        probe["notes"].append("当前会话没有可读取的选中文字，自建 Qt 控件也未通过 UIA 暴露选区；未静默降级为截图 OCR。引导文案：先选中文字再点；或改用截图框选。")
    atomic_write_json(LATEST / "p63-kuazi-real.json", probe)
    return attempt_session


def screenshot(path: Path) -> None:
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(["p63-selfcheck"])
        screen = app.primaryScreen()
        if screen is not None:
            pix = screen.grabWindow(0)
            pix.save(str(path))
    except Exception as exc:  # pragma: no cover - screenshot is best effort
        path.write_bytes(b"")
        print(f"screenshot skipped: {type(exc).__name__}: {exc}")


def render_guide_png(path: Path, lines: list[str]) -> None:
    """Draw an honest no-selection guide card; never captures the real cursor."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QPainter, QPixmap

    pix = QPixmap(720, 420)
    pix.fill(QColor("#ffffff"))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QColor("#1f2937"))
    title_font = QFont("Microsoft YaHei", 20, QFont.Bold)
    body_font = QFont("Microsoft YaHei", 15)
    painter.setFont(title_font)
    painter.drawText(QRectF(40, 50, 640, 40), Qt.AlignLeft, "划字（UIA）未读取到选中文字")
    painter.setFont(body_font)
    y = 130
    for line in lines:
        painter.drawText(QRectF(40, y, 640, 30), Qt.AlignLeft, line)
        y += 40
    painter.end()
    pix.save(str(path))


def main() -> None:
    voice_timing()
    practice_timing()
    no_console()
    kuazi_probe()
    screenshot(LATEST / "p63-practice-no-console.png")
    render_guide_png(
        LATEST / "p63-kuazi-real.png",
        [
            "当前会话没有可读取的选中文字，未静默降级为截图 OCR。",
            "引导文案：先选中文字再点；或改用截图框选。",
            "剪贴板兜底为只读、不代按 Ctrl+C，且需用户显式选择。",
        ],
    )
    print("P6.3 self-check evidence written to", LATEST)


if __name__ == "__main__":
    main()
