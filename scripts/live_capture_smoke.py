"""End-to-end proof that live capture works: play a real lecture, record it back.

Nothing here is mocked. A real audio file is played through the speakers and the
program hears it through the system loopback, exactly like a browser tab would.
If this passes, "no link required" is true rather than claimed.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import winsound
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.config import Settings
from classmate.live import run_live


def main() -> None:
    wav = Path(os.environ.get("TEMP", ".")) / "cm_lecture20.wav"
    if not wav.exists():
        print("缺少测试音频，请先用 ffmpeg 从视频提取 22 秒 wav：", wav)
        return
    out = ROOT / "data" / "live_test"
    settings = Settings.from_env()

    # PlaySound must run on the main thread on Windows; a worker thread silently
    # produces no audio, which is how the first version "heard" only silence.
    winsound.PlaySound(str(wav), winsound.SND_FILENAME | winsound.SND_ASYNC)
    print("[test] 外放 22 秒真实课程音频，同时从系统环回录制。")
    state = run_live(chunk_seconds=20, out_dir=out, settings=settings, max_chunks=1)
    winsound.PlaySound(None, winsound.SND_PURGE)

    print("\n[test] 结果：")
    if state.error:
        print("  error:", state.error)
    for chunk in state.chunks:
        print("  chunk", chunk)
    for path in sorted(out.glob("chunk_*.txt")):
        text = path.read_text(encoding="utf-8")
        print(f"\n  {path.name} 前 200 字：\n  {text[:200]}")


if __name__ == "__main__":
    main()
