"""Persistent local Whisper worker.

The model load costs 10-12 seconds on the reference laptop. Loading it inside
every CLI process made a 4-minute p17 run pay that tax twice (once for the run,
once for any retry), and the Streamlit live path has the same problem. This
module keeps one worker process alive and serves transcription jobs over
localhost HTTP.

It is deliberately small and local-only:

* one model per process, selected by the same ``_asr_candidates`` helper as the
  in-process fallback;
* a content-addressed transcript cache, so rerunning the same video does not
  re-decode audio;
* a short-audio queue for desktop voice questions, decoded serially against the
  same cached model;
* a bearer token stored under ``data/asr_worker.token``, so a random web page
  cannot ask the worker to read an arbitrary local file;
* a bounded idle timeout, so a spare Python process does not live forever.

If the worker cannot start, ``transcribe_with_whisper`` and the voice path fall
back to the old in-process path. The worker is an optimization, not a new
failure mode.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

from .config import Settings
from .models import SubtitleCue
from .utils import atomic_write_json, atomic_write_text, read_json
from .winproc import hidden_subprocess_kwargs


DEFAULT_IDLE_SECONDS = 1800.0
MAX_JOBS_KEPT = 32
# Short desktop questions are at most a few seconds of 16 kHz mono audio. The
# decoded PCM/WAV payload is capped so a malformed request cannot grow the
# worker memory; the JSON body that carries base64 is capped a little higher.
MAX_SHORT_AUDIO_BYTES = 3 * 1024 * 1024
SHORT_BODY_CAP = 5 * 1024 * 1024
DEFAULT_SHORT_TIMEOUT = 30.0
# Polling backoff ladders: short desktop questions are answered in well under a
# second when warm, so probe fast first and slow down to avoid waking the
# worker HTTP thread on a long video decode.
SHORT_POLL_LADDER = (0.03, 0.05, 0.10, 0.20)
LONG_POLL_LADDER = (0.10, 0.20, 0.50)


def _poll_delay(ladder: tuple[float, ...], attempt: int) -> float:
    return ladder[min(max(0, attempt), len(ladder) - 1)]


def token_path(settings: Settings) -> Path:
    return Path(settings.data_dir) / "asr_worker.token"


def load_token(settings: Settings) -> str:
    explicit = os.environ.get("CLASSMATE_ASR_WORKER_TOKEN", "").strip()
    if explicit:
        return explicit
    path = token_path(settings)
    if path.exists():
        try:
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        except OSError:
            pass
    value = secrets.token_hex(24)
    atomic_write_text(path, value + "\n")
    return value


def worker_url(settings: Settings) -> str:
    return f"http://127.0.0.1:{int(settings.asr_worker_port)}"


def _json_request(
    settings: Settings,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    body = None
    headers = {"X-ClassMate-Token": load_token(settings)}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urlrequest.Request(worker_url(settings) + path, data=body, headers=headers, method=method)
    try:
        with urlrequest.urlopen(req, timeout=timeout) as response:
            data = response.read()
        parsed = json.loads(data.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (urlerror.URLError, TimeoutError, OSError, ValueError):
        return None


def health(settings: Settings, *, timeout: float = 1.5) -> dict[str, Any] | None:
    result = _json_request(settings, "GET", "/health", timeout=timeout)
    if not result or not result.get("ok"):
        return None
    if Path(str(result.get("data_dir") or "")).resolve() != Path(settings.data_dir).resolve():
        return None
    return result


def _file_fingerprint(path: Path) -> str:
    """Cheap content fingerprint: first/last MiB plus size.

    Hashing a 500MB lecture would add seconds to every first run. The head/tail
    sample is enough to distinguish two different lectures and is deterministic
    across run directories, which is what the cache needs.
    """
    stat = path.stat()
    digest = hashlib.sha256()
    digest.update(str(stat.st_size).encode("ascii"))
    with path.open("rb") as fh:
        digest.update(fh.read(1024 * 1024))
        if stat.st_size > 1024 * 1024:
            fh.seek(max(0, stat.st_size - 1024 * 1024))
            digest.update(fh.read(1024 * 1024))
    return digest.hexdigest()


def cache_key(
    *,
    video_path: str | Path,
    settings: Settings,
    language: str | None,
    hotwords: str,
    beam_size: int,
) -> str:
    path = Path(video_path)
    raw = {
        "video": _file_fingerprint(path),
        "model": settings.whisper_model,
        "language": language or "auto",
        "hotwords": hotwords,
        "beam": int(beam_size),
        "compute": settings.asr_compute_type,
    }
    return hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _cache_path(settings: Settings, key: str) -> Path:
    return Path(settings.data_dir) / "asr_cache" / f"{key}.json"


def _read_cache(settings: Settings, key: str) -> list[SubtitleCue] | None:
    payload = read_json(_cache_path(settings, key), {}) or {}
    cues = payload.get("cues") if isinstance(payload, dict) else None
    if not isinstance(cues, list):
        return None
    out: list[SubtitleCue] = []
    for item in cues:
        if not isinstance(item, dict):
            continue
        try:
            out.append(SubtitleCue(start=float(item["start"]), end=float(item["end"]), text=str(item["text"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out or None


def _write_cache(settings: Settings, key: str, cues: list[SubtitleCue], meta: dict[str, Any]) -> None:
    atomic_write_json(
        _cache_path(settings, key),
        {
            "cues": [cue.to_dict() for cue in cues],
            "meta": meta,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        },
    )


class ASRWorker:
    def __init__(self, settings: Settings, *, idle_seconds: float = DEFAULT_IDLE_SECONDS) -> None:
        self.settings = settings
        self.idle_seconds = max(60.0, float(idle_seconds))
        self.lock = threading.Lock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.last_activity = time.time()
        self.started_at = datetime.now().isoformat(timespec="seconds")
        # Short desktop questions share one model and are decoded serially:
        # faster-whisper is not documented thread-safe, and a preview tick must
        # never enter the model concurrently with the final transcription.
        # PriorityQueue lets the final question jump ahead of queued previews;
        # queued previews are cancelled as soon as a final request arrives.
        self._short_queue: "queue.PriorityQueue[tuple[int, int, str, dict[str, Any], threading.Event]]" = queue.PriorityQueue()
        self._short_decode_lock = threading.Lock()
        self._short_seq = 0
        self._short_aborts: dict[str, threading.Event] = {}
        threading.Thread(target=self._short_dispatch, name="asr-short", daemon=True).start()

    def _touch(self) -> None:
        self.last_activity = time.time()

    def _job(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            job = self.jobs.get(job_id)
            return dict(job) if job else None

    def _set_job(self, job_id: str, **updates: Any) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job:
                job.update(updates)

    # -- short desktop questions -------------------------------------------

    def _decode_short_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload.get("audio")
        if isinstance(raw, str):
            try:
                audio = base64.b64decode(raw.encode("ascii"), validate=True)
            except (ValueError, UnicodeEncodeError) as exc:
                raise ValueError(f"音频不是合法的 base64：{type(exc).__name__}") from exc
        elif isinstance(raw, (bytes, bytearray)):
            audio = bytes(raw)
        else:
            raise ValueError("缺少音频数据")
        if not audio:
            raise ValueError("音频为空")
        if len(audio) > MAX_SHORT_AUDIO_BYTES:
            raise ValueError(f"音频过长：{len(audio)} 字节")
        audio_format = str(payload.get("audio_format") or "pcm_f32").strip().lower()
        if audio_format not in {"pcm_f32", "wav"}:
            raise ValueError(f"不支持的音频格式：{audio_format}")
        try:
            sample_rate = int(payload.get("sample_rate") or 16000)
        except (TypeError, ValueError) as exc:
            raise ValueError("sample_rate 非法") from exc
        if sample_rate <= 0:
            raise ValueError("sample_rate 非法")
        priority = str(payload.get("priority") or "final").strip().lower()
        if priority not in {"final", "preview"}:
            priority = "final"
        return {
            "audio": audio,
            "audio_format": audio_format,
            "sample_rate": sample_rate,
            "language": str(payload.get("language") or self.settings.asr_language or "auto"),
            "hotwords": str(payload.get("hotwords") if "hotwords" in payload else self.settings.whisper_hotwords or ""),
            "model": str(payload.get("model") or ""),
            "priority": priority,
        }

    def start_short_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        short = self._decode_short_payload(payload)
        priority = short["priority"]
        job_id = uuid.uuid4().hex
        abort = threading.Event()
        with self.lock:
            if priority == "final":
                # A final question preempts every queued preview and nudges a
                # running preview to stop at its next segment boundary.
                for other_id, other in self.jobs.items():
                    if other.get("kind") != "short" or other.get("priority") != "preview":
                        continue
                    if other.get("status") == "queued":
                        other["status"] = "cancelled"
                        other["message"] = "已被最终转写取代"
                        other["finished_at"] = datetime.now().isoformat(timespec="seconds")
                    self._short_aborts.get(other_id, threading.Event()).set()
            if len(self.jobs) >= MAX_JOBS_KEPT:
                for old_id in sorted(self.jobs, key=lambda item: self.jobs[item].get("created_ts", 0))[:8]:
                    self.jobs.pop(old_id, None)
            self.jobs[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "progress": 0.0,
                "message": "排队中",
                "text": "",
                "cached": False,
                "error": "",
                "kind": "short",
                "priority": priority,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "created_ts": time.time(),
                "finished_at": "",
                "seconds": 0.0,
            }
            self._short_seq += 1
            seq = self._short_seq
            self._short_aborts[job_id] = abort
        self._touch()
        self._short_queue.put((0 if priority == "final" else 1, seq, job_id, short, abort))
        return {"job_id": job_id}

    def _short_dispatch(self) -> None:
        while True:
            _prio, _seq, job_id, payload, abort = self._short_queue.get()
            try:
                job = self._job(job_id)
                if not job or job.get("status") == "cancelled":
                    continue
                self._run_short_job(job_id, payload, abort)
            except Exception:
                self._set_job(job_id, status="error", message="转写失败", error="short dispatch 异常")
            finally:
                with self.lock:
                    self._short_aborts.pop(job_id, None)
                self._short_queue.task_done()

    def _load_short_model(self, requested: str) -> Any:
        from dataclasses import replace

        from .scanner import _asr_candidates, _load_whisper_model

        wanted: list[str] = []
        for name in (requested.strip(), str(self.settings.whisper_model or "")):
            if name and name not in wanted:
                wanted.append(name)
        errors: list[str] = []
        for name in wanted:
            load_settings = (
                self.settings
                if name == str(self.settings.whisper_model or "")
                else replace(self.settings, whisper_model=name)
            )
            for device, compute_type in _asr_candidates(self.settings):
                try:
                    return _load_whisper_model(load_settings, device, compute_type)
                except Exception as exc:
                    errors.append(f"{name}/{device}/{compute_type}: {type(exc).__name__}: {exc}")
        raise RuntimeError("；".join(errors) or "没有可用的 Whisper 模型")

    def _run_short_job(
        self, job_id: str, payload: dict[str, Any], abort: threading.Event | None = None
    ) -> None:
        started = time.time()
        existing = self._job(job_id) or {}
        queued_s = round(time.time() - float(existing.get("created_ts") or started), 3)
        self._set_job(
            job_id,
            status="running",
            message="加载转写模型",
            progress=0.02,
            queued_s=queued_s,
        )
        self._touch()
        try:
            import numpy as np

            from .scanner import _add_nvidia_dll_dirs
            from .voice_input import _resample, wav_bytes_to_audio

            if abort is not None and abort.is_set():
                self._set_job(
                    job_id, status="cancelled", message="已被最终转写取代",
                    finished_at=datetime.now().isoformat(timespec="seconds"),
                    seconds=round(time.time() - started, 2),
                )
                return
            _add_nvidia_dll_dirs()
            model = self._load_short_model(payload.get("model") or "")
            raw_audio: bytes = payload["audio"]
            if payload["audio_format"] == "wav":
                samples = wav_bytes_to_audio(raw_audio)
            else:
                if len(raw_audio) % 4:
                    raise ValueError("PCM float32 长度非法")
                samples = np.frombuffer(raw_audio, dtype="<f4")
                if int(payload["sample_rate"]) != 16000:
                    samples = _resample(samples, int(payload["sample_rate"]), 16000)
            if samples.size == 0:
                self._set_job(
                    job_id,
                    status="done",
                    progress=1.0,
                    message="无有效语音",
                    text="",
                    cached=False,
                    finished_at=datetime.now().isoformat(timespec="seconds"),
                    seconds=round(time.time() - started, 2),
                )
                self._touch()
                return

            hotwords = str(payload.get("hotwords") or "").strip()
            language = str(payload.get("language") or "auto").strip().lower()
            run_language = None if language in {"", "auto", "detect"} else language
            # The in-process short-voice path transcribes Chinese explicitly; keep
            # that default unless the caller passes another language.
            if run_language is None:
                run_language = "zh"
            text_parts: list[str] = []
            cancelled = False
            with self._short_decode_lock:
                if abort is not None and abort.is_set():
                    cancelled = True
                else:
                    segments, _ = model.transcribe(
                        samples,
                        vad_filter=True,
                        language=run_language,
                        beam_size=1,
                        best_of=1,
                        without_timestamps=True,
                        condition_on_previous_text=False,
                        initial_prompt=hotwords or None,
                    )
                    for seg in segments:
                        if abort is not None and abort.is_set():
                            cancelled = True
                            break
                        piece = seg.text.strip()
                        if piece:
                            text_parts.append(piece)
            if cancelled:
                self._set_job(
                    job_id, status="cancelled", message="已被最终转写取代",
                    finished_at=datetime.now().isoformat(timespec="seconds"),
                    seconds=round(time.time() - started, 2),
                )
                self._touch()
                return
            text = " ".join(text_parts)
            self._set_job(
                job_id,
                status="done",
                progress=1.0,
                message="转写完成",
                text=text,
                cached=False,
                finished_at=datetime.now().isoformat(timespec="seconds"),
                seconds=round(time.time() - started, 2),
            )
            self._touch()
        except Exception as exc:
            self._set_job(
                job_id,
                status="error",
                message="转写失败",
                error=f"{type(exc).__name__}: {exc}",
                finished_at=datetime.now().isoformat(timespec="seconds"),
                seconds=round(time.time() - started, 2),
            )
            self._touch()

    def warmup(self, model: str = "") -> dict[str, Any]:
        """Load the short-voice model in this worker; never raise into HTTP."""
        from .scanner import _WHISPER_CACHE

        try:
            self._load_short_model(model)
            return {"ok": True, "model": model or self.settings.whisper_model, "loaded": bool(_WHISPER_CACHE)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "loaded": bool(_WHISPER_CACHE)}

    def start_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        video_path = str(payload.get("video_path") or "").strip()
        if not video_path:
            raise ValueError("缺少 video_path")
        path = Path(video_path)
        if not path.is_file():
            raise FileNotFoundError(f"找不到视频文件：{video_path}")
        language = str(payload.get("language") or self.settings.asr_language or "auto").strip()
        hotwords = (
            str(payload.get("hotwords"))
            if "hotwords" in payload
            else str(self.settings.whisper_hotwords or "")
        ).strip()
        beam_size = max(1, int(payload.get("beam_size") or self.settings.whisper_beam_size or 1))
        key = cache_key(
            video_path=path,
            settings=self.settings,
            language=language,
            hotwords=hotwords,
            beam_size=beam_size,
        )
        cached = _read_cache(self.settings, key)
        job_id = uuid.uuid4().hex
        with self.lock:
            # Keep the process bounded even if a caller polls many short jobs.
            if len(self.jobs) >= MAX_JOBS_KEPT:
                for old_id in sorted(self.jobs, key=lambda item: self.jobs[item].get("created_ts", 0))[:8]:
                    self.jobs.pop(old_id, None)
            self.jobs[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "progress": 0.0,
                "message": "排队中",
                "cues": [],
                "cached": False,
                "error": "",
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "created_ts": time.time(),
                "finished_at": "",
                "seconds": 0.0,
            }
        self._touch()
        if cached is not None:
            self._set_job(
                job_id,
                status="done",
                progress=1.0,
                message="命中转写缓存",
                cues=[cue.to_dict() for cue in cached],
                cached=True,
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            return {"job_id": job_id, "cached": True}
        thread = threading.Thread(
            target=self._run_job,
            args=(job_id, path, language, hotwords, beam_size, key),
            name=f"asr-job-{job_id[:8]}",
            daemon=True,
        )
        thread.start()
        return {"job_id": job_id, "cached": False}

    def _run_job(
        self,
        job_id: str,
        path: Path,
        language: str,
        hotwords: str,
        beam_size: int,
        key: str,
    ) -> None:
        started = time.time()
        self._set_job(job_id, status="running", message="加载转写模型", progress=0.02)
        self._touch()
        try:
            from .scanner import (
                _add_nvidia_dll_dirs,
                _asr_candidates,
                _detect_whisper_language,
                _load_whisper_model,
                _run_whisper,
            )

            _add_nvidia_dll_dirs()
            language_value = language.strip().lower()
            auto_language = language_value in {"", "auto", "detect"}
            run_language = None if auto_language else language_value
            prompt = hotwords if run_language and run_language.startswith("zh") else None
            errors: list[str] = []
            for device, compute_type in _asr_candidates(self.settings):
                try:
                    self._set_job(job_id, message=f"加载模型 {device}/{compute_type}", progress=0.05)
                    model = _load_whisper_model(self.settings, device, compute_type)
                    if auto_language:
                        try:
                            detected, probability = _detect_whisper_language(model, path)
                            if detected:
                                run_language = detected
                            if detected.startswith("zh") and probability >= 0.5:
                                prompt = hotwords or None
                        except Exception:
                            pass

                    def progress(value: float) -> None:
                        self._set_job(
                            job_id,
                            progress=min(0.99, 0.08 + 0.9 * max(0.0, min(1.0, float(value)))),
                            message=f"转写中 {int(max(0.0, min(1.0, float(value))) * 100)}%",
                        )

                    cues = _run_whisper(
                        model,
                        path,
                        self.settings,
                        run_language,
                        prompt,
                        progress=progress,
                        beam_size=beam_size,
                    )
                    meta = {
                        "model": self.settings.whisper_model,
                        "device": device,
                        "compute_type": compute_type,
                        "language": run_language or "auto",
                        "seconds": round(time.time() - started, 2),
                    }
                    _write_cache(self.settings, key, cues, meta)
                    self._set_job(
                        job_id,
                        status="done",
                        progress=1.0,
                        message=f"转写完成 · {len(cues)} 段",
                        cues=[cue.to_dict() for cue in cues],
                        cached=False,
                        finished_at=datetime.now().isoformat(timespec="seconds"),
                        seconds=round(time.time() - started, 2),
                    )
                    self._touch()
                    return
                except Exception as exc:
                    errors.append(f"{device}/{compute_type}: {type(exc).__name__}: {exc}")
                    if device == "cuda":
                        print(f"[asr-worker] CUDA failed, trying CPU: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            raise RuntimeError("；".join(errors) or "没有可用的 Whisper 设备")
        except Exception as exc:
            self._set_job(
                job_id,
                status="error",
                message="转写失败",
                error=f"{type(exc).__name__}: {exc}",
                finished_at=datetime.now().isoformat(timespec="seconds"),
                seconds=round(time.time() - started, 2),
            )
            self._touch()

    def health(self) -> dict[str, Any]:
        from .scanner import _asr_runtime, _WHISPER_CACHE

        device, compute = _asr_runtime(self.settings)
        return {
            "ok": True,
            "pid": os.getpid(),
            "data_dir": str(self.settings.data_dir),
            "started_at": self.started_at,
            "model": self.settings.whisper_model,
            "device": device,
            "compute_type": compute,
            "loaded": bool(_WHISPER_CACHE),
            "short": True,
            "jobs": len(self.jobs),
        }

    def idle_expired(self) -> bool:
        with self.lock:
            active = any(job.get("status") in {"queued", "running"} for job in self.jobs.values())
        return not active and (time.time() - self.last_activity) >= self.idle_seconds


class _Handler(BaseHTTPRequestHandler):
    server_version = "ClassMateASR/1.0"
    worker: ASRWorker
    token: str

    def log_message(self, _format: str, *args: Any) -> None:
        return

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-ClassMate-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return self.headers.get("X-ClassMate-Token", "") == self.token

    def _read_json(self, body_cap: int) -> dict[str, Any]:
        try:
            size = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            size = 0
        if size <= 0 or size > body_cap:
            return {}
        data = self.rfile.read(size)
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _payload(self) -> dict[str, Any]:
        return self._read_json(2 * 1024 * 1024)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204, {})

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send(401, {"ok": False, "error": "bad token"})
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "/health":
            self.worker._touch()
            self._send(200, self.worker.health())
            return
        if path.startswith("/jobs/"):
            job_id = path[len("/jobs/") :]
            job = self.worker._job(job_id)
            if job is None:
                self._send(404, {"ok": False, "error": "job not found"})
            else:
                self._send(200, {"ok": True, **job})
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send(401, {"ok": False, "error": "bad token"})
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "/transcribe":
            payload = self._payload()
            try:
                result = self.worker.start_job(payload)
            except Exception as exc:
                self._send(400, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                return
            self._send(202, {"ok": True, **result})
            return
        if path == "/transcribe_short":
            payload = self._read_json(SHORT_BODY_CAP)
            try:
                result = self.worker.start_short_job(payload)
            except Exception as exc:
                self._send(400, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                return
            self._send(202, {"ok": True, **result})
            return
        if path == "/warmup":
            payload = self._payload()
            result = self.worker.warmup(str(payload.get("model") or ""))
            self._send(200, {"ok": bool(result.get("ok")), **result})
            return
        if path == "/shutdown":
            self._send(200, {"ok": True})
            # give the response a moment to flush, then stop the server
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        self._send(404, {"ok": False, "error": "not found"})


def transcribe_via_worker(
    video_path: str | Path,
    settings: Settings,
    *,
    language: str | None = None,
    hotwords: str = "",
    beam_size: int | None = None,
    progress=None,
    timeout: float = 1800.0,
) -> list[SubtitleCue] | None:
    """Return cues from the worker, or ``None`` so the caller can fall back."""
    if not getattr(settings, "asr_worker_enabled", True):
        return None
    base = ensure_worker(settings)
    if not base:
        return None
    payload = {
        "video_path": str(Path(video_path).resolve()),
        "language": language or settings.asr_language,
        "hotwords": hotwords or settings.whisper_hotwords,
        "beam_size": int(beam_size or settings.whisper_beam_size),
    }
    started = _json_request(settings, "POST", "/transcribe", payload, timeout=15.0)
    if not started or not started.get("job_id"):
        return None
    job_id = str(started["job_id"])
    deadline = time.time() + max(30.0, float(timeout))
    last_progress = -1.0
    attempt = 0
    while time.time() < deadline:
        job = _json_request(settings, "GET", f"/jobs/{job_id}", timeout=5.0)
        if not job:
            time.sleep(_poll_delay(LONG_POLL_LADDER, attempt))
            attempt += 1
            continue
        value = float(job.get("progress") or 0.0)
        if progress and value >= last_progress + 0.02:
            last_progress = value
            progress(min(1.0, max(0.0, value)))
        if job.get("status") == "done":
            cues: list[SubtitleCue] = []
            for item in job.get("cues") or []:
                if not isinstance(item, dict):
                    continue
                try:
                    cues.append(SubtitleCue(start=float(item["start"]), end=float(item["end"]), text=str(item["text"])))
                except (KeyError, TypeError, ValueError):
                    continue
            return cues
        if job.get("status") == "error":
            print(f"[asr-worker] {job.get('error') or '转写失败'}", file=sys.stderr, flush=True)
            return None
        time.sleep(_poll_delay(LONG_POLL_LADDER, attempt))
        attempt += 1
    print("[asr-worker] 等待转写超时，回退到当前进程转写", file=sys.stderr, flush=True)
    return None


def transcribe_short_via_worker(
    audio: Any,
    settings: Settings,
    *,
    sample_rate: int = 16000,
    hotwords: str = "",
    language: str | None = None,
    model: str | None = None,
    timeout: float = DEFAULT_SHORT_TIMEOUT,
    priority: str = "final",
) -> str | None:
    """Transcribe a short desktop question through the persistent worker.

    Returns the folded transcript, ``""`` for an empty clip, or ``None`` when
    the worker is unavailable/failed so the caller can fall back in-process.
    """
    if not getattr(settings, "asr_worker_enabled", True):
        return None
    base = ensure_worker(settings)
    if not base:
        return None
    import base64

    import numpy as np

    arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return ""
    payload = {
        "audio_format": "pcm_f32",
        "audio": base64.b64encode(arr.tobytes()).decode("ascii"),
        "sample_rate": int(sample_rate),
        "language": language or settings.asr_language,
        "hotwords": hotwords or settings.whisper_hotwords,
        "model": model or "",
        "priority": "preview" if str(priority).lower() == "preview" else "final",
    }
    started = _json_request(settings, "POST", "/transcribe_short", payload, timeout=10.0)
    if not started or not started.get("job_id"):
        return None
    job_id = str(started["job_id"])
    deadline = time.time() + max(5.0, float(timeout))
    attempt = 0
    while time.time() < deadline:
        job = _json_request(settings, "GET", f"/jobs/{job_id}", timeout=5.0)
        if not job:
            time.sleep(_poll_delay(SHORT_POLL_LADDER, attempt))
            attempt += 1
            continue
        if job.get("status") == "done":
            return str(job.get("text") or "")
        if job.get("status") == "cancelled":
            return ""
        if job.get("status") == "error":
            print(f"[asr-worker] 短音频转写失败：{job.get('error') or '未知错误'}", file=sys.stderr, flush=True)
            return None
        time.sleep(_poll_delay(SHORT_POLL_LADDER, attempt))
        attempt += 1
    print("[asr-worker] 短音频转写超时，回退到当前进程转写", file=sys.stderr, flush=True)
    return None


def warmup_worker(settings: Settings, *, model: str = "", timeout: float = 60.0) -> bool:
    """Ask the persistent worker to preload its model; ``False`` means unavailable."""
    if not getattr(settings, "asr_worker_enabled", True):
        return False
    base = ensure_worker(settings)
    if not base:
        return False
    result = _json_request(settings, "POST", "/warmup", {"model": model}, timeout=timeout)
    return bool(result and result.get("ok"))


_LAST_SPAWN = 0.0
_SPAWN_FAILED_AT = 0.0
# One in-process caller spawns/waits for the worker; concurrent callers queue
# here and then reuse the healthy worker instead of hitting the old 8s guard,
# returning "" and forcing a slow in-process Whisper reload on the first clip.
_ENSURE_LOCK = threading.Lock()


def ensure_worker(settings: Settings) -> str:
    """Start the worker if needed and return its base URL, or an empty string."""
    with _ENSURE_LOCK:
        return _ensure_worker_locked(settings)


def _ensure_worker_locked(settings: Settings) -> str:
    global _LAST_SPAWN, _SPAWN_FAILED_AT
    if health(settings) is not None:
        return worker_url(settings)
    now = time.time()
    if now - _SPAWN_FAILED_AT < 30.0:
        return ""
    if now - _LAST_SPAWN < 8.0:
        # A previous spawn from this process has not answered /health yet (or
        # its process is still coming up). Wait briefly for it instead of
        # returning "" and triggering the in-process fallback.
        deadline = _LAST_SPAWN + 8.0
        while time.time() < deadline:
            if health(settings, timeout=1.0) is not None:
                return worker_url(settings)
            time.sleep(0.3)
    _LAST_SPAWN = time.time()
    load_token(settings)
    log_path = settings.data_dir / "logs" / "asr_worker.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    args = [
        sys.executable,
        "-m",
        "classmate.asr_worker",
        "--port",
        str(int(settings.asr_worker_port)),
        "--idle-timeout",
        str(int(DEFAULT_IDLE_SECONDS)),
    ]
    try:
        with log_path.open("ab") as log:
            subprocess.Popen(
                args,
                cwd=str(settings.root),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=(os.name != "nt"),
                **hidden_subprocess_kwargs(),
            )
    except Exception:
        _SPAWN_FAILED_AT = time.time()
        return ""
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if health(settings, timeout=1.0) is not None:
            return worker_url(settings)
        time.sleep(0.4)
    _SPAWN_FAILED_AT = time.time()
    print(f"[asr-worker] 启动超时，日志：{log_path}", file=sys.stderr, flush=True)
    return ""


def serve(settings: Settings, *, port: int | None = None, idle_timeout: float = DEFAULT_IDLE_SECONDS) -> int:
    worker = ASRWorker(settings, idle_seconds=idle_timeout)
    handler = type("BoundASRHandler", (_Handler,), {"worker": worker, "token": load_token(settings)})
    httpd = ThreadingHTTPServer(("127.0.0.1", int(port or settings.asr_worker_port)), handler)
    httpd.daemon_threads = True

    def idle_loop() -> None:
        while True:
            time.sleep(5.0)
            if worker.idle_expired():
                print("[asr-worker] 空闲超时，退出", file=sys.stderr, flush=True)
                httpd.shutdown()
                return

    threading.Thread(target=idle_loop, name="asr-idle", daemon=True).start()
    print(f"[asr-worker] listening on 127.0.0.1:{httpd.server_address[1]}", file=sys.stderr, flush=True)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClassMate persistent Whisper worker")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--idle-timeout", type=float, default=DEFAULT_IDLE_SECONDS)
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    return serve(settings, port=args.port, idle_timeout=args.idle_timeout)


if __name__ == "__main__":
    raise SystemExit(main())
