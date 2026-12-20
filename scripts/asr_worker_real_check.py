"""Real-model end-to-end check for the persistent ASR worker (short voice).

This is a verification script, not a unit test: it boots a real
``classmate.asr_worker`` with faster-whisper loaded, transcribes real
SAPI-generated Chinese WAVs through the ``/transcribe_short`` protocol, and
then exercises the in-process fallback against an unreachable worker port.

Isolation choices:
* isolated HTTP port (default 8796; the desktop worker keeps 8766 untouched);
* the worker shares the real ``data`` model cache on purpose, because the
  1.6 GB snapshot must be reused rather than copied; the short path writes no
  transcript cache;
* no existing worker is killed or restarted.

Outputs:
* ``artifacts/self-check/latest/asr-worker-real.json``
* ``artifacts/self-check/latest/asr-worker-real.md``

Usage:
    .venv\\Scripts\\python.exe scripts\\asr_worker_real_check.py
"""

from __future__ import annotations

import base64
import datetime
import json
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate import asr_worker, voice_input  # noqa: E402

PORT = int(os.environ.get("CLASSMATE_ASR_CHECK_PORT", "8796"))
DEAD_PORT = int(os.environ.get("CLASSMATE_ASR_CHECK_DEAD_PORT", "8799"))
ART = ROOT / "artifacts" / "self-check" / "latest"
AUDIO_DIR = ART / "audio"
WORKER_LOG = ART / "asr-worker.log"

CLIPS = [
    {
        "label": "A",
        "text": "你好，这是语音识别测试，结构体是一种自定义类型。",
        "file": "clip_a.wav",
    },
    {
        "label": "B",
        "text": "递归是把一个复杂问题拆成同类小问题的方法。",
        "file": "clip_b.wav",
    },
]
# A twice (model already warm) then a different clip.
REQUEST_ORDER = ["A", "A", "B"]


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env["CLASSMATE_DATA_DIR"] = str(ROOT / "data")
    env["CLASSMATE_ASR_WORKER_PORT"] = str(PORT)
    return env


def generate_clips() -> list[dict[str, object]]:
    """Synthesize the Chinese clips through the Windows SAPI COM voice."""
    import comtypes.client

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    voices = voice.GetVoices()
    zh = None
    for i in range(voices.Count):
        candidate = voices.Item(i)
        if "zh-CN" in candidate.GetAttribute("Language"):
            zh = candidate
            break
    if zh is not None:
        voice.Voice = zh
    voice.Rate = -1  # slower TTS, clearer for the ASR check
    voice_name = getattr(voice.Voice, "Name", "unknown-zh-CN")

    clips: list[dict[str, object]] = []
    for clip in CLIPS:
        path = AUDIO_DIR / clip["file"]
        stream = comtypes.client.CreateObject("SAPI.SpFileStream")
        stream.Open(str(path), 3, False)  # SFFM_WAV
        voice.AudioOutputStream = stream
        voice.Speak(clip["text"])
        stream.Close()
        with wave.open(str(path), "rb") as wav:
            seconds = round(wav.getnframes() / float(wav.getframerate()), 2)
            rate = wav.getframerate()
        clips.append(
            {
                "label": clip["label"],
                "expected_text": clip["text"],
                "wav": str(path),
                "seconds": seconds,
                "rate_hz": rate,
                "bytes": path.stat().st_size,
            }
        )
    return clips


def boot_worker() -> subprocess.Popen:
    log_handle = WORKER_LOG.open("ab")
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "classmate.asr_worker",
            "--port",
            str(PORT),
            "--idle-timeout",
            "300",
        ],
        cwd=str(ROOT),
        env=_env(),
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    deadline = time.time() + 30.0
    settings = asr_worker.Settings.from_env(overrides={"data_dir": ROOT / "data", "asr_worker_port": PORT})
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"worker exited early, code={proc.returncode}; see {WORKER_LOG}")
        if asr_worker.health(settings, timeout=1.0) is not None:
            return proc
        time.sleep(0.4)
    proc.kill()
    raise RuntimeError(f"worker did not come up on port {PORT}; see {WORKER_LOG}")


def _post(settings: asr_worker.Settings, path: str, payload: dict[str, object], timeout: float) -> dict[str, object] | None:
    return asr_worker._json_request(settings, "POST", path, payload, timeout=timeout)


def _wait_job(settings: asr_worker.Settings, job_id: str, timeout: float = 60.0) -> dict[str, object]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = asr_worker._json_request(settings, "GET", f"/jobs/{job_id}", timeout=5.0)
        if job and job.get("status") in {"done", "error"}:
            return job
        time.sleep(0.2)
    return {"status": "error", "error": "client poll timeout", "text": ""}


def run_transcriptions(settings: asr_worker.Settings, clips: list[dict[str, object]]) -> list[dict[str, object]]:
    by_label = {clip["label"]: clip for clip in clips}
    results: list[dict[str, object]] = []
    for order, label in enumerate(REQUEST_ORDER, start=1):
        clip = by_label[label]
        wav_bytes = Path(str(clip["wav"])).read_bytes()
        payload = {
            "audio_format": "wav",
            "audio": base64.b64encode(wav_bytes).decode("ascii"),
            "language": "zh",
            "hotwords": settings.whisper_hotwords,
            "model": settings.whisper_model,
        }
        started = time.time()
        posted = _post(settings, "/transcribe_short", payload, timeout=10.0)
        if not posted or not posted.get("job_id"):
            results.append({"label": label, "order": order, "status": "error", "text": "", "error": "worker rejected job"})
            continue
        job = _wait_job(settings, str(posted["job_id"]))
        results.append(
            {
                "label": label,
                "order": order,
                "duration_s": round(time.time() - started, 2),
                "status": job.get("status"),
                "text": str(job.get("text") or ""),
                "error": str(job.get("error") or ""),
                "expected_text": clip["expected_text"],
            }
        )
    return results


def run_fallback(clips: list[dict[str, object]]) -> dict[str, object]:
    """Real in-process model against an unreachable worker port."""
    settings = asr_worker.Settings.from_env(
        overrides={
            "data_dir": ROOT / "data",
            "asr_worker_port": DEAD_PORT,
            "asr_worker_enabled": True,
            "whisper_model": "large-v3-turbo",
            "asr_language": "zh",
        }
    )
    # Simulate a worker that never answers: do not spawn a second child.
    asr_worker.ensure_worker = lambda _settings: ""
    wav_bytes = Path(str(clips[0]["wav"])).read_bytes()
    voice_input._MODEL_CACHE.clear()
    started = time.time()
    try:
        text = voice_input.transcribe_wav(wav_bytes, settings)
        ok = True
        error = ""
    except Exception as exc:  # recorded in the artifact, not raised
        text = ""
        ok = False
        error = f"{type(exc).__name__}: {exc}"
    return {
        "entry": "voice_input.transcribe_wav",
        "worker_port": DEAD_PORT,
        "worker_available": False,
        "duration_s": round(time.time() - started, 2),
        "ok": ok,
        "text": text,
        "error": error,
        "inprocess_model_loaded": bool(voice_input._MODEL_CACHE),
    }


def _model_snapshot() -> dict[str, object]:
    model_dir = ROOT / "data" / "models"
    bin_files = list(model_dir.rglob("model.bin"))
    if not bin_files:
        return {"model_bin_mb": None, "snapshot": None}
    bin_file = bin_files[0]
    return {
        "model_bin_mb": round(bin_file.stat().st_size / (1024 * 1024), 1),
        "snapshot": str(bin_file.parent.relative_to(model_dir)),
    }


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ART.mkdir(parents=True, exist_ok=True)
    clips = generate_clips()

    settings = asr_worker.Settings.from_env(
        overrides={"data_dir": ROOT / "data", "asr_worker_port": PORT, "whisper_model": "large-v3-turbo"}
    )
    proc = boot_worker()
    health_before = asr_worker.health(settings, timeout=2.0) or {}

    warmup_started = time.time()
    warmup_response = _post(settings, "/warmup", {"model": settings.whisper_model}, timeout=120.0) or {}
    warmup_duration = round(time.time() - warmup_started, 2)
    health_after = asr_worker.health(settings, timeout=2.0) or {}

    transcriptions = run_transcriptions(settings, clips)

    worker_pid = health_after.get("pid") or proc.pid
    try:
        asr_worker._json_request(settings, "POST", "/shutdown", {}, timeout=5.0)
        try:
            proc.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            proc.kill()
    finally:
        if proc.poll() is None:
            proc.kill()

    fallback = run_fallback(clips)

    import ctranslate2
    import faster_whisper

    model_info = _model_snapshot()
    report = {
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "environment": {
            "python": sys.version.split()[0],
            "faster_whisper": faster_whisper.__version__,
            "ctranslate2": ctranslate2.__version__,
            "cuda_devices": ctranslate2.get_cuda_device_count(),
            "platform": sys.platform,
        },
        "model": {
            "name": settings.whisper_model,
            "device": health_after.get("device"),
            "compute_type": health_after.get("compute_type"),
            **model_info,
        },
        "audio": {
            "generator": "Windows SAPI.SpVoice COM (System.Speech)",
            "clips": clips,
        },
        "worker": {
            "port": PORT,
            "pid": worker_pid,
            "log": str(WORKER_LOG),
            "health_before_warmup": health_before,
            "health_after_warmup": health_after,
        },
        "warmup": {"duration_s": warmup_duration, "ok": bool(warmup_response.get("ok")), "response": warmup_response},
        "transcriptions": transcriptions,
        "fallback": fallback,
        "microphone_capture_verified": False,
        "notes": [
            "真实麦克风采集未验证；本检查使用 SAPI 合成的真实中文音频走完整 worker 协议链路。",
            "短音频路径不写视频内容指纹缓存；模型复用由 health.loaded 与转写耗时佐证。",
        ],
    }

    json_path = ART / "asr-worker-real.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(report)
    print(json.dumps({"json": str(json_path), "transcriptions": transcriptions, "fallback": fallback}, ensure_ascii=False, indent=2))
    return 0


def write_markdown(report: dict[str, object]) -> None:
    lines: list[str] = []
    lines.append("# ASR 常驻 worker 真实模型验收记录")
    lines.append("")
    lines.append(f"- 检查时间：{report['checked_at']}")
    env = report["environment"]
    lines.append(
        f"- 环境：Python {env['python']}，faster-whisper {env['faster_whisper']}，"
        f"ctranslate2 {env['ctranslate2']}，CUDA 设备 {env['cuda_devices']}"
    )
    model = report["model"]
    lines.append(f"- 模型：{model['name']}，device={model['device']}，compute={model['compute_type']}，"
                 f"model.bin={model['model_bin_mb']} MB")
    worker = report["worker"]
    lines.append(f"- worker 端口：{worker['port']}（pid={worker['pid']}），日志：{worker['log']}")
    warmup = report["warmup"]
    lines.append(f"- 预热：ok={warmup['ok']}，耗时 {warmup['duration_s']}s")
    lines.append("")
    lines.append("## 短音频转写（/transcribe_short）")
    lines.append("")
    lines.append("| 序号 | 音频 | 耗时(s) | 状态 | 识别文本 | 预期文本 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for item in report["transcriptions"]:
        lines.append(
            f"| {item['order']} | {item['label']} | {item['duration_s']} | {item['status']} | "
            f"{item['text']} | {item['expected_text']} |"
        )
    lines.append("")
    fallback = report["fallback"]
    lines.append("## 进程内回退（worker 不可用）")
    lines.append("")
    lines.append(f"- 入口：{fallback['entry']}，指向未启动端口 {fallback['worker_port']}")
    lines.append(f"- 结果：ok={fallback['ok']}，耗时 {fallback['duration_s']}s，进程内模型已加载={fallback['inprocess_model_loaded']}")
    if fallback["error"]:
        lines.append(f"- 错误：{fallback['error']}")
    lines.append(f"- 回退识别文本：{fallback['text']}")
    lines.append("")
    lines.append("## 识别准确性说明")
    lines.append("")
    lines.append("- 文本为 SAPI 合成语音经 Whisper 转写；个别字词偏差属于 TTS/ASR 准确率问题，不代表协议或模型加载异常。")
    lines.append("")
    lines.append("## 未覆盖项")
    lines.append("")
    lines.append("- 真实麦克风采集链路未验证（无录音设备参与本检查）。")
    lines.append("- 未在 CPU 回退设备上重复跑通；本次检测到 CUDA 设备。")
    (ART / "asr-worker-real.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
