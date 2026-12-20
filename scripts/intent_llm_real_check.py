"""Real-LLM check for the ambiguous-tail intent fallback.

Run from the repo root with the project venv:

    .venv/Scripts/python.exe scripts/intent_llm_real_check.py

Uses the configured real OpenAI-compatible model (``.env``) for a small set of
boundary sentences, then verifies timeout / quota (HTTP 429) / disconnect
fallback through local failure servers. Writes evidence to
``artifacts/self-check/latest/intent-llm-real.json``. Never prints the API key.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "artifacts" / "self-check" / "latest" / "intent-llm-real.json"

from classmate.config import Settings  # noqa: E402
from classmate.tutor import intent  # noqa: E402

CASES = [
    ("我们目前进行到哪一步啦", "meta"),
    ("周末好呀", "chat"),
    ("切片扩容之后底层数组会变吗", "study"),
    ("帮我计时四十分钟", "action"),
    ("这个例子还能再举一个吗", "study"),
]


class _FailureHandler(BaseHTTPRequestHandler):
    mode = "429"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.mode == "timeout":
            time.sleep(9.0)
            payload = b'{"choices":[{"message":{"content":"chat"}}]}'
            code = 200
        else:
            payload = b'{"error":{"message":"simulated quota exceeded","code":"rate_limit"}}'
            code = 429
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except Exception:
            pass

    def log_message(self, *_args) -> None:
        return


def _serve(mode: str) -> tuple[ThreadingHTTPServer, str]:
    handler = type(f"Handler_{mode}", (_FailureHandler,), {"mode": mode})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def main() -> int:
    settings = Settings.from_env()
    result: dict = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "configured": bool(settings.llm_configured),
        "endpoint_host": urlparse(settings.llm_base_url).netloc,
        "model": settings.text_model,
        "cases": [],
        "fallback": [],
        "ok": False,
    }
    if not settings.llm_configured:
        result["reason"] = "LLM 未配置（缺少 CLASSMATE_LLM_BASE_URL/CLASSMATE_LLM_API_KEY）；真实模型未验证"
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(result["reason"])
        return 2

    all_ok = True
    for text, expected in CASES:
        started = time.perf_counter()
        label = intent.classify_intent(text, settings=settings)
        elapsed = round(time.perf_counter() - started, 3)
        ok = label == expected
        all_ok = all_ok and ok
        row = {"text": text, "expected": expected, "label": label, "ok": ok, "elapsed_s": elapsed}
        result["cases"].append(row)
        print(f"[{'OK' if ok else 'MISMATCH'}] {text!r} -> {label} (expected {expected}, {elapsed:.2f}s)")

    # Rule sanity: unambiguous phrases must not wait for or depend on the model.
    for text, expected in (("现在讲到什么地方了", "meta"), ("开始专注 45 分钟", "action")):
        label = intent.classify_intent(text, settings=settings)
        ok = label == expected
        all_ok = all_ok and ok
        result["cases"].append({"text": text, "expected": expected, "label": label, "ok": ok, "rule": True})
        print(f"[{'OK' if ok else 'MISMATCH'}] rule {text!r} -> {label}")

    # 1) HTTP 429 quota error on a rule-meta sentence: must fall back to rules (meta).
    server, base = _serve("429")
    try:
        bad = Settings.from_env(overrides={"llm_base_url": base, "llm_api_key": "test-key"})
        started = time.perf_counter()
        label = intent.classify_intent("现在讲到什么地方了", settings=bad)
        elapsed = round(time.perf_counter() - started, 3)
        ok = label == "meta"
        all_ok = all_ok and ok
        row = {"case": "quota_429", "text": "现在讲到什么地方了", "expected": "meta", "label": label, "ok": ok, "elapsed_s": elapsed}
        result["fallback"].append(row)
        print(f"[{'OK' if ok else 'FAIL'}] 429 fallback -> {label} ({elapsed:.2f}s)")
    finally:
        server.shutdown(); server.server_close()

    # 2) Disconnect (closed local port) on an ambiguous sentence: default study.
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    bad = Settings.from_env(overrides={"llm_base_url": f"http://127.0.0.1:{port}", "llm_api_key": "test-key"})
    started = time.perf_counter()
    label = intent.classify_intent("周末好呀", settings=bad)
    elapsed = round(time.perf_counter() - started, 3)
    ok = label == "study"
    all_ok = all_ok and ok
    result["fallback"].append({"case": "disconnect", "text": "周末好呀", "expected": "study", "label": label, "ok": ok, "elapsed_s": elapsed})
    print(f"[{'OK' if ok else 'FAIL'}] disconnect fallback -> {label} ({elapsed:.2f}s)")

    # 3) Timeout (8s client timeout): rule fallback default study, no exception.
    server, base = _serve("timeout")
    try:
        bad = Settings.from_env(overrides={"llm_base_url": base, "llm_api_key": "test-key"})
        started = time.perf_counter()
        label = intent.classify_intent("周末好呀", settings=bad)
        elapsed = round(time.perf_counter() - started, 3)
        ok = label == "study" and elapsed >= 7.0
        all_ok = all_ok and ok
        result["fallback"].append({"case": "timeout", "text": "周末好呀", "expected": "study", "label": label, "ok": ok, "elapsed_s": elapsed})
        print(f"[{'OK' if ok else 'FAIL'}] timeout fallback -> {label} ({elapsed:.2f}s)")
    finally:
        server.shutdown(); server.server_close()

    result["ok"] = all_ok
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {OUT} ok={all_ok}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
