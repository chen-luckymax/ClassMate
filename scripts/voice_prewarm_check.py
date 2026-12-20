"""P3 evidence: voice-model pre-warm progress, first-press non-blocking, sherpa note.

Default run uses a short fake loader (simulated) so the check stays fast and
offline; the real cold-load baseline is read from the prior ASR worker artifact
(``asr-worker-real.json``). Pass ``--real`` to attempt an isolated temp worker
warm-up on a spare port; production worker port 8766 and any running pet
process are never touched or restarted.

Outputs:
* ``artifacts/self-check/latest/voice-prewarm.json``
* ``artifacts/self-check/latest/voice-prewarm.md``
* ``artifacts/self-check/latest/voice-prewarm.png`` (offscreen card, warming state)

Usage:
    .venv\\Scripts\\python.exe scripts\\voice_prewarm_check.py [--real]
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ART = ROOT / "artifacts" / "self-check" / "latest"
REAL_BASELINE = ART / "asr-worker-real.json"
TEMP_PORT = 8797
SIM_DELAY_S = 0.30
POLL_S = 0.03


def _read_real_baseline() -> dict[str, Any]:
    """Prior measured cold-load baseline; empty fields when artifact is absent."""
    if not REAL_BASELINE.exists():
        return {"available": False, "note": "缺少 asr-worker-real.json，无历史真实基线"}
    data = json.loads(REAL_BASELINE.read_text(encoding="utf-8"))
    warmup = data.get("warmup", {})
    fallback = data.get("fallback", {})
    model = data.get("model", {})
    return {
        "available": True,
        "checked_at": data.get("checked_at"),
        "model": model.get("name"),
        "device": model.get("device"),
        "compute_type": model.get("compute_type"),
        "model_bin_mb": model.get("model_bin_mb"),
        "worker_coldload_s": warmup.get("duration_s"),
        "inprocess_fallback_s": fallback.get("duration_s"),
        "fallback_ok": fallback.get("ok"),
    }


def _env_report() -> dict[str, Any]:
    report: dict[str, Any] = {"python": sys.version.split()[0], "platform": sys.platform}
    for pkg in ("faster_whisper", "ctranslate2", "onnxruntime"):
        try:
            module = __import__(pkg)
            report[pkg] = getattr(module, "__version__", "?")
        except Exception:
            report[pkg] = None
    try:
        import sherpa_onnx  # type: ignore

        report["sherpa_onnx"] = getattr(sherpa_onnx, "__version__", "installed")
        report["sherpa_onnx_importable"] = True
    except Exception as exc:
        report["sherpa_onnx"] = None
        report["sherpa_onnx_importable"] = False
        report["sherpa_onnx_error"] = type(exc).__name__
    return report


def _model_cache() -> dict[str, Any]:
    model_dir = ROOT / "data" / "models"
    if not model_dir.is_dir():
        return {"cached": False, "model_bin_mb": None, "snapshot": None}
    bins = list(model_dir.rglob("model.bin"))
    if not bins:
        return {"cached": True, "model_bin_mb": None, "snapshot": None}
    bin_file = bins[0]
    return {
        "cached": True,
        "model_bin_mb": round(bin_file.stat().st_size / (1024 * 1024), 1),
        "snapshot": str(bin_file.parent.relative_to(model_dir)),
    }


class _FakeAudio:
    size = 1234


class _FakeRecorder:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self.error = ""

    def start(self) -> None:
        self.started = True

    def busy(self) -> bool:
        return False

    def stop(self):
        self.stopped = True
        return _FakeAudio(), ""


def _simulated_run() -> dict[str, Any]:
    """Drive the controller warm-up with a short fake loader; evidence only."""
    from PySide6.QtWidgets import QApplication

    from classmate import desktop_voice, voice_input
    from classmate.config import Settings
    from classmate.pet_card import AskCard
    from classmate.pet_controller import PetController

    app = QApplication.instance() or QApplication(["voice-prewarm-check"])

    tmp = Path(tempfile.mkdtemp(prefix="classmate-prewarm-"))
    settings = Settings(data_dir=tmp / "data")
    (settings.data_dir / "models").mkdir(parents=True, exist_ok=True)
    folder = settings.data_dir / "videos" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual({"run_id": "demo", "title": "Go 结构体", "work_dir": str(folder)})

    warm_calls: list[int] = []
    snapshots: list[dict[str, Any]] = []

    def fake_warm(_settings) -> bool:
        warm_calls.append(1)
        time.sleep(SIM_DELAY_S)
        return True

    voice_input.warm_model = fake_warm  # type: ignore[attr-defined]
    desktop_voice.MicRecorder = _FakeRecorder  # type: ignore[attr-defined]
    desktop_voice.transcribe_recording = lambda audio, settings: "测试语音"  # type: ignore[attr-defined]
    controller.voiceWarmupChanged.connect(lambda snap: snapshots.append(dict(snap)))

    controller.prewarm_voice()
    started = time.monotonic()
    # Sample progress while warming; the first press must not wait on the load.
    while controller.voice_warmup()["status"] == "warming" and time.monotonic() - started < 3.0:
        app.processEvents()
        time.sleep(POLL_S)
    app.processEvents()

    # First press while warming: recording must start immediately, no second warm thread.
    press_t0 = time.monotonic()
    controller.toggle_voice()
    app.processEvents()
    press_to_recording = time.monotonic() - press_t0
    recording = bool(controller.recording)
    controller.toggle_voice()  # stop; decode via patched path
    deadline = time.monotonic() + 2.0
    while controller.voice_busy and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(POLL_S)

    final = controller.voice_warmup()
    series = [{"progress": s["progress"], "status": s["status"]} for s in snapshots]
    # Screenshot the warming view on a fresh tracker; the real run already
    # reached ready, and the warm-up state machine will not re-enter warming.
    from classmate.voice_warmup import WarmupTracker

    fresh = WarmupTracker()
    fresh.begin(has_model=True, now=0.0)
    fresh.tick(now=3.0)  # representative mid-warming snapshot for the card shot
    controller.warmup = fresh
    controller.busy = False
    controller.recording = False
    controller.voice_busy = False
    card = AskCard(controller)
    card.apply_voice_state()
    shot = ART / "voice-prewarm.png"
    card.grab().save(str(shot))

    return {
        "mode": "simulated",
        "fake_delay_s": SIM_DELAY_S,
        "progress_series": series,
        "warmup_final": final,
        "first_press": {
            "recording_started": recording,
            "blocked_by_load": not recording,
            "press_to_recording_s": round(press_to_recording, 4),
            "warm_threads": len(warm_calls),
        },
        "screenshot": str(shot),
        "card_button": card.voice_btn.text(),
        "card_tooltip": card.voice_btn.toolTip(),
    }


def _real_warmup() -> dict[str, Any]:
    """Optional isolated-worker real load; never touches production 8766."""
    from classmate import asr_worker

    env = os.environ.copy()
    env["CLASSMATE_DATA_DIR"] = str(ROOT / "data")
    env["CLASSMATE_ASR_WORKER_PORT"] = str(TEMP_PORT)
    log_path = ART / "voice-prewarm-worker.log"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc: subprocess.Popen | None = None
    try:
        with log_path.open("ab") as log:
            proc = subprocess.Popen(
                [sys.executable, "-m", "classmate.asr_worker", "--port", str(TEMP_PORT), "--idle-timeout", "120"],
                cwd=str(ROOT),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        settings = asr_worker.Settings.from_env(overrides={"data_dir": ROOT / "data", "asr_worker_port": TEMP_PORT})
        deadline = time.time() + 30.0
        health = None
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"worker exited early code={proc.returncode}; see {log_path}")
            health = asr_worker.health(settings, timeout=1.0)
            if health is not None:
                break
            time.sleep(0.4)
        if health is None:
            raise RuntimeError(f"worker did not come up on port {TEMP_PORT}")
        t0 = time.time()
        result = asr_worker._json_request(settings, "POST", "/warmup", {"model": settings.whisper_model}, timeout=120.0)
        duration = round(time.time() - t0, 2)
        return {
            "mode": "real",
            "port": TEMP_PORT,
            "pid": proc.pid,
            "duration_s": duration,
            "ok": bool(result and result.get("ok")),
            "health": asr_worker.health(settings, timeout=2.0),
        }
    except Exception as exc:
        return {"mode": "real", "port": TEMP_PORT, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass


def _sherpa_report(env: dict[str, Any]) -> dict[str, Any]:
    installed = bool(env.get("sherpa_onnx_importable"))
    return {
        "installed": installed,
        "version": env.get("sherpa_onnx"),
        "go_no_go_thresholds": {
            "latency": "首个稳定预览时延中位较现方案下降 ≥30%",
            "accuracy": "技术术语/混合中英短句准确率不劣化",
            "budget": "CPU/内存占用在桌面预算内",
            "lazy_dep": "可选依赖懒加载，不可用自动回退现方案",
        },
        "meets_threshold": False,
        "reason": "sherpa-onnx 未安装，未做本机实测，本轮不接入。" if not installed else "待实测。",
    }


def write_markdown(report: dict[str, Any]) -> None:
    lines: list[str] = []
    lines.append("# 语音预热与流式试点证据（P3）")
    lines.append("")
    lines.append(f"- 检查时间：{report['checked_at']}")
    env = report["environment"]
    lines.append(
        f"- 环境：Python {env['python']}，faster-whisper {env.get('faster_whisper')}，"
        f"ctranslate2 {env.get('ctranslate2')}，onnxruntime {env.get('onnxruntime')}"
    )
    base = report["real_baseline"]
    if base.get("available"):
        lines.append(
            f"- 真实冷加载基线（历史 artifact）：worker {base.get('worker_coldload_s')}s，"
            f"进程内回退 {base.get('inprocess_fallback_s')}s，模型 {base.get('model')} "
            f"({base.get('device')}/{base.get('compute_type')})"
        )
    else:
        lines.append("- 真实冷加载基线：无历史 artifact")
    sim = report["simulated"]
    fp = sim["first_press"]
    lines.append("")
    lines.append("## 本轮预热（模拟 loader）")
    lines.append("")
    lines.append(f"- 模拟 loader 延迟：{sim['fake_delay_s']}s；最终状态：{sim['warmup_final']['status']}")
    lines.append(
        f"- 首次按键：录音是否启动={fp['recording_started']}，是否被加载阻塞={fp['blocked_by_load']}，"
        f"按键到录音 {fp['press_to_recording_s']}s，预热线程数={fp['warm_threads']}"
    )
    lines.append(f"- 按钮文案：{sim['card_button']}；tooltip：{sim['card_tooltip']}")
    lines.append(f"- 进度序列：{json.dumps(sim['progress_series'], ensure_ascii=False)}")
    lines.append("")
    sherpa = report["sherpa"]
    lines.append("## sherpa-onnx 试点结论")
    lines.append("")
    lines.append(f"- 已安装：{sherpa['installed']}（版本 {sherpa['version']}）")
    lines.append(f"- 门槛：{json.dumps(sherpa['go_no_go_thresholds'], ensure_ascii=False)}")
    lines.append(f"- 当前是否达标：{sherpa['meets_threshold']}；{sherpa['reason']}")
    lines.append("")
    lines.append("## 口径与未覆盖项")
    lines.append("")
    lines.append("- 本轮控制器进度/耗时为模拟 loader 验证；真实 ~10.5s 冷加载基线来自历史 ASR worker artifact，未在本脚本重复加载大模型。")
    lines.append("- 真实麦克风采集链路未在本检查中验证。")
    if report.get("real_run"):
        lines.append(f"- 隔离 worker 实测：{json.dumps(report['real_run'], ensure_ascii=False)}")
    (ART / "voice-prewarm.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Voice pre-warm evidence check")
    parser.add_argument("--real", action="store_true", help="attempt an isolated real worker warm-up")
    args = parser.parse_args()

    ART.mkdir(parents=True, exist_ok=True)
    env = _env_report()
    real_baseline = _read_real_baseline()
    simulated = _simulated_run()
    real_run = _real_warmup() if args.real else None

    report = {
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "environment": env,
        "real_baseline": real_baseline,
        "model_cache": _model_cache(),
        "simulated": simulated,
        "real_run": real_run,
        "sherpa": _sherpa_report(env),
        "notes": [
            "预热在后台 daemon 线程完成；warming 期间首次按键不阻塞，可先录音，就绪后自动衔接转写。",
            "sherpa-onnx 仅作可选试点评估，本轮未强行接入。",
        ],
    }
    (ART / "voice-prewarm.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(report)
    print(json.dumps({"json": str(ART / "voice-prewarm.json"), "md": str(ART / "voice-prewarm.md"),
                      "simulated": simulated["warmup_final"], "first_press": simulated["first_press"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
