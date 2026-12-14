"""Find at least one model this account can actually call.

The models endpoint lists everything the catalogue has, including models the
account never activated, so it cannot answer "what am I allowed to use".
Only a real call can. 404 responses are free, so sweeping the whole catalogue is
cheap; we stop as soon as we have a usable model because that is the only fact
that matters.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from classmate.config import Settings
from classmate.llm import OpenAICompatibleClient

# Chat-capable families only. Image/video/embedding models would answer 404 for a
# different reason and muddy the result.
SKIP = ("seedream", "seedance", "seed3d", "embedding", "seed-audio", "seed-translation", "seed-character")


def main() -> None:
    settings = Settings.from_env()
    base = settings.llm_base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}
    with httpx.Client(timeout=30) as http:
        resp = http.get(f"{base}/models", headers=headers)
        resp.raise_for_status()
        ids = [m["id"] for m in resp.json().get("data", [])]

    candidates = [i for i in ids if not any(s in i for s in SKIP)]
    print(f"目录里 {len(ids)} 个模型，可对话候选 {len(candidates)} 个。逐一试调用：\n")

    usable: list[str] = []
    for model in candidates:
        client = OpenAICompatibleClient(settings)
        try:
            text = client.chat([{"role": "user", "content": "回一个字：通"}], model=model, max_tokens=8)
            usable.append(model)
            print(f"  OK    {model}   -> {text.strip()[:30]}")
        except Exception as exc:
            msg = str(exc)
            tag = "未开通" if "ModelNotOpen" in msg else "不存在" if "NotFound" in msg else "其他"
            print(f"  --    {model}   [{tag}]")
        finally:
            client.close()
        if len(usable) >= 3:
            break

    print()
    if usable:
        print("可以用：" + "、".join(usable))
    else:
        print("这个账号一个都用不了。问题在账号或地域，不在模型 ID。")


if __name__ == "__main__":
    main()
