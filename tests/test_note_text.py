"""The shared example/result rule: code stays text, the result stays a picture."""

from __future__ import annotations

from classmate.note_text import normalize_note_markdown


EXERCISE = """## 练习

```go
package main

func main() { println("张三") }
```
![](figures/code_04.png)

运行结果：

```text
张三
```

![](figures/run_04.png)
"""


def test_code_figure_is_dropped_and_code_is_kept():
    out = normalize_note_markdown(EXERCISE)
    assert "package main" in out
    assert "figures/code_04.png" not in out


def test_output_text_is_dropped_and_result_picture_is_kept():
    out = normalize_note_markdown(EXERCISE)
    assert "figures/run_04.png" in out
    assert "```text" not in out
    assert "运行结果：" in out


def test_label_and_order_survive():
    out = normalize_note_markdown(EXERCISE)
    assert out.index("## 练习") < out.index("package main") < out.index("运行结果：")
    assert out.index("运行结果：") < out.index("figures/run_04.png")


def test_change_pair_keeps_code_and_result_picture_only():
    note = (
        "```go-change\npackage main\n```\n\n"
        "![](figures/change_code_1.png)\n\n"
        "改后运行结果：\n\n"
        "```text\n{\"Age\":24}\n```\n\n"
        "![](figures/change_run_1.png)\n"
    )
    out = normalize_note_markdown(note)
    assert "package main" in out
    assert "figures/change_code_1.png" not in out
    assert "```text" not in out
    assert '{"Age":24}' not in out
    assert "figures/change_run_1.png" in out
    assert out.count("改后运行结果：") == 1
    # 再跑一遍必须稳定，不会把图片也删掉。
    assert normalize_note_markdown(out) == out


def test_code_without_a_figure_is_untouched():
    note = "```go\npackage main\n```\n\n后面是一段说明。\n"
    assert normalize_note_markdown(note) == note


def test_output_without_a_picture_keeps_its_text():
    note = "运行结果：\n\n```text\n张三\n```\n"
    assert normalize_note_markdown(note) == note


def test_unrelated_picture_further_down_is_not_swallowed():
    note = (
        "```go\npackage main\n```\n\n"
        "这里是一整段解释文字，不是图片。\n\n"
        "![代码图](figures/code_09.png)\n"
    )
    out = normalize_note_markdown(note)
    assert "figures/code_09.png" in out


def test_plain_screenshot_is_never_dropped():
    note = "```go\npackage main\n```\n\n![截图](images/frame_01.png)\n"
    assert "images/frame_01.png" in normalize_note_markdown(note)


def test_unclosed_fence_does_not_crash():
    note = "```go\npackage main\nfunc main() {}\n"
    assert "func main()" in normalize_note_markdown(note)


def test_tilde_fence_is_handled():
    note = "~~~go\npackage main\n~~~\n\n![代码图](figures/code_1.png)\n"
    out = normalize_note_markdown(note)
    assert "package main" in out
    assert "figures/code_1.png" not in out


def test_normalizing_twice_changes_nothing():
    once = normalize_note_markdown(EXERCISE)
    assert normalize_note_markdown(once) == once
