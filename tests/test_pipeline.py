from __future__ import annotations

import json
from pathlib import Path

from classmate.config import Settings
from classmate.orchestrator import Orchestrator
from classmate.profile import DEFAULT_PROFILE
from classmate.utils import atomic_write_json, read_json
from scripts.make_fixture import make_fixture


class FakeLLM:
    def available(self) -> bool:
        return True

    def chat(self, messages, **kwargs):
        return """## 数组下标从 0 开始        [00:00]

**这一节解决什么问题**
不看这一节，你会把第一个元素写成 a[1]。

**先跑起来**
```python
a = [1, 2, 3]
print(a[0])
```
预期输出：1

**逐行拆解**
a 是列表，`a[0]` 取第一个位置。

**和 Python 的区别**
Go 的数组长度固定，Python 的 list 可以追加。这一节只比较你会的 Python。

**会踩的坑**
本节没有额外报错。

**试一试**
把 `a[0]` 改成 9，再打印整个列表。
"""

    def json_chat(self, *args, **kwargs):
        raise AssertionError("not expected")

    def close(self):
        pass


def test_pipeline_with_fixture_and_fake_llm(tmp_path):
    fixture = make_fixture(tmp_path / "fixture", duration=16, fps=1)
    root = tmp_path / "project"
    root.mkdir()
    atomic_write_json(root / "learner.json", DEFAULT_PROFILE)
    settings = Settings.from_env(overrides={
        "root": root,
        "data_dir": tmp_path / "data",
        "enable_ocr": False,
        "enable_llm_ocr_review": False,
        "enable_vision": False,
        "section_target_seconds": 10,
        "max_section_seconds": 20,
        "compact_note_mode": False,
    })
    orch = Orchestrator(settings, llm=FakeLLM())
    try:
        result = orch.run(fixture["video"], subtitle_path=fixture["subtitle"], run_id="test_run")
    finally:
        orch.close()
    note = Path(result.note_path).read_text(encoding="utf-8")
    assert "# " in note
    assert "数组下标从 0 开始" in note
    assert Path(result.timeline_path).exists()
    report = read_json(result.report_path)
    assert report["status"] == "completed"
    # Frame capture is off by default now: the note draws its own figures instead
    # of screenshotting the lecture, so an empty curation record is correct here.
    assert report["curation"]["total"] == 0
    assert report["critic"]["sections"] >= 1
    assert not (settings.data_dir / "videos" / "test_run" / "curation.json").exists()

