from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run(cmd, cwd=None, timeout=900):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"cmd": [str(x) for x in cmd], "returncode": proc.returncode, "stdout": proc.stdout[-12000:], "stderr": proc.stderr[-12000:]}


def main() -> int:
    venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists() and Path(sys.executable).resolve() != venv_py.resolve() and os.environ.get("CLASSMATE_VERIFY_REEXEC") != "1":
        env = dict(os.environ)
        env["CLASSMATE_VERIFY_REEXEC"] = "1"
        proc = subprocess.run([str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]], cwd=ROOT, env=env)
        return proc.returncode
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="also run real-model live_smoke.py")
    parser.add_argument("--offline", action="store_true", help="run only deterministic pipeline checks (default)")
    args = parser.parse_args()
    py = sys.executable
    checks = []
    checks.append(run([py, "-m", "pytest", "-q"], cwd=ROOT))
    checks.append(run(["go", "test", "./..."], cwd=ROOT / "profile_service"))
    checks.append(run([py, "scripts/make_fixture.py"], cwd=ROOT))
    doctor = run([py, "-m", "classmate", "doctor", "--json"], cwd=ROOT)
    checks.append(doctor)
    if args.live:
        checks.append(run([py, "scripts/live_smoke.py"], cwd=ROOT, timeout=1200))
    environment = {}
    try:
        doctor_json = json.loads(doctor["stdout"])
        environment = {k: bool(v.get("ok")) for k, v in doctor_json.get("checks", {}).items()}
    except Exception as exc:
        environment = {"parse_error": str(exc)}
    core_ok = bool(
        environment.get("opencv") or environment.get("ffmpeg")
    ) and bool(environment.get("go")) and bool(environment.get("streamlit")) and bool(environment.get("llm"))
    ok = all(item["returncode"] == 0 for item in checks) and core_ok
    report = {
        "ok": ok,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "python": sys.version,
        "cwd": str(ROOT),
        "checks": checks,
        "environment": environment,
        "ready_for": {
            "local_video": bool(environment.get("opencv") or environment.get("ffmpeg")),
            "bilibili": bool(environment.get("yt_dlp")),
            "ocr": bool(environment.get("rapidocr")),
            "ui": bool(environment.get("streamlit")),
            "llm": bool(environment.get("llm")),
            "vlm": False,
        },
        "note": "This is a pipeline verification report, not a substitute for human image-usefulness evaluation.",
    }
    out = ROOT / "artifacts" / "verification_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": ok, "report": str(out), "environment": environment, "checks": [{"cmd": c["cmd"], "returncode": c["returncode"]} for c in checks]}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
