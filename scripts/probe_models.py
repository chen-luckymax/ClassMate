"""Probe every candidate model id and report which one the account can actually use.

Ark returns 404 ModelNotOpen for models that exist but are not activated, and a
different error for models that do not exist at all. Telling the two apart is the
whole point: the fix is different. Keys are never printed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classmate.config import Settings
from classmate.llm import OpenAICompatibleClient

CANDIDATES = [
    "doubao-seed-2-0-lite-260428",
    "doubao-seed-2-0-mini-260428",
    "doubao-seed-2-0-pro-260215",
    "doubao-seed-2-1-lite-260915",
    "doubao-seed-2-1-turbo-260628",
    "doubao-seed-evolving",
]


def main() -> None:
    settings = Settings.from_env()
    for model in CANDIDATES:
        client = OpenAICompatibleClient(settings)
        try:
            text = client.chat([{"role": "user", "content": "回一个字：通"}], model=model, max_tokens=8)
            print(f"OK    {model}  -> {text.strip()[:20]}")
        except Exception as exc:
            msg = str(exc)
            if "ModelNotOpen" in msg:
                verdict = "未开通"
            elif "NotFound" in msg or "not found" in msg.lower():
                verdict = "不存在"
            else:
                verdict = "其他错误"
            print(f"FAIL  {model}  -> {verdict}: {msg[:120]}")
        finally:
            client.close()


if __name__ == "__main__":
    main()
