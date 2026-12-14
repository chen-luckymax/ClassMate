"""Per-section code policy must match the compact path.

The compact validator already rejects Go blocks in meeting/training notes and
skips execution for them. The sectioned critic used to compile every block
unconditionally, so a meeting slice containing Go passed with
``code_compiles=True`` and even spawned ``go build``.
"""

import classmate.critic as critic_module
from classmate.config import Settings
from classmate.critic import Critic
from classmate.models import SectionDraft, SectionSpec, SubtitleCue
from classmate.scenarios import COURSE, MEETING, TRAINING


def _review(markdown: str, scenario, monkeypatch=None):
    spec = SectionSpec(
        id="s1",
        index=1,
        start=0.0,
        end=600.0,
        title_hint="评审",
        cues=[SubtitleCue(0.0, 600.0, "讨论灰度和回滚，张伟负责。")],
    )
    draft = SectionDraft(id="s1", index=1, title="评审", start=0.0, end=600.0, markdown=markdown)
    return Critic(Settings()).review(draft, spec, {}, scenario=scenario)


MEETING_WITH_GO = """## 灰度        [00:00]

**这段在说什么**
讨论切流。

**定下了什么**
先切 10%。

**谁负责 / 什么时候**
张伟，周五。

**这一段认领了什么**
这段没有认领。

**分歧或风险**
没有。

```go
package main

import "fmt"

func main() { fmt.Println("hi") }
```
"""

MEETING_PLAIN = """## 灰度        [00:00]

**这段在说什么**
讨论切流。

**定下了什么**
先切 10%。

**谁负责 / 什么时候**
张伟，周五。

**这一段认领了什么**
这段没有认领。

**分歧或风险**
没有。
"""

TRAINING_WITH_TEXT = """## 登录        [00:00]

**做什么**
登录后台。

**怎么做**
打开页面，输入账号。

**做完会看到**
进入工作台。

**容易卡住的点**
验证码过期。

```text
$ classmate run meeting.mp4 --scenario meeting
```
"""


def test_meeting_go_block_is_rejected_without_compiling(monkeypatch):
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("meeting code must not be compiled")

    monkeypatch.setattr(critic_module, "check_code_blocks", fail_if_called)

    report = _review(MEETING_WITH_GO, MEETING)

    assert report["verdict"] == "revise"
    assert report["checks"]["code_policy_ok"] is False
    assert "code_compiles" not in report["checks"]
    assert any("不该出现 Go 代码块" in issue for issue in report["issues"])


def test_meeting_without_code_passes_policy():
    report = _review(MEETING_PLAIN, MEETING)
    assert report["checks"]["code_policy_ok"] is True
    assert report["verdict"] == "pass", report["issues"]


def test_training_allows_text_output_blocks():
    report = _review(TRAINING_WITH_TEXT, TRAINING)
    assert report["checks"]["code_policy_ok"] is True
    assert "code_compiles" not in report["checks"]


def test_course_still_compiles_code(monkeypatch):
    calls = []

    def fake_compile(markdown):
        calls.append(markdown)
        return True, ""

    monkeypatch.setattr(critic_module, "check_code_blocks", fake_compile)

    report = _review(MEETING_WITH_GO, COURSE)

    assert calls, "course path must still run the code compiler"
    assert report["checks"]["code_compiles"] is True
    assert "code_policy_ok" not in report["checks"]
