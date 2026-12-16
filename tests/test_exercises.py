"""Tests for extracting answerable exercises from generated notes."""

from classmate.exercises import extract_exercises, exercise_key_for, question_for_display


SECTION_NOTE = """## 03 结构体与方法 [00:12]

### 先跑起来

```go
package main

func main() {}
```

### 试一试

把 `SetName` 改成指针接收者，观察原值是否变化。

```go
package main

type Dog struct{ Name string }

func (d Dog) SetName(n string) { d.Name = n }

func main() {
    d := Dog{Name: "旺财"}
    d.SetName("来福")
    println(d.Name)
}
```

改完应输出“来福”。

### 会踩的坑

值接收者改的是副本。
"""


def test_extracts_section_try_with_parent_source():
    items = extract_exercises(SECTION_NOTE)
    assert len(items) == 1
    ex = items[0]
    assert ex.title == "试一试"
    assert "03 结构体" in ex.source
    assert ex.language == "go"
    assert "func (d Dog) SetName" in ex.code
    # The editable code is not duplicated inside the question prose.
    assert "```" not in ex.question
    assert "指针接收者" in ex.question
    assert "改完应输出" in ex.question


def test_closing_synthesis_exercise():
    note = """## 易错点

- 值接收者不回写

## 练习

下面程序串起嵌入与指针接收者，请只改一处。

```go
package main

func main() {}
```

> 来源：第 3 节 · 00:12
"""
    items = extract_exercises(note)
    assert len(items) == 1
    ex = items[0]
    assert ex.title == "练习"
    assert "串起嵌入与指针" in ex.question
    assert "来源" not in ex.question
    assert ex.code.startswith("package main")


def test_bold_label_exercise_is_supported():
    note = """## 某节

**试一试**：把循环改成倒序。

```go
package main
func main() {}
```

**会踩的坑**：边界差一。
"""
    items = extract_exercises(note)
    assert len(items) == 1
    assert items[0].title == "试一试"
    assert "倒序" in items[0].question
    assert "某节" in items[0].source


def test_deeper_heading_does_not_close_exercise_but_sibling_does():
    note = """### 试一试

题目说明。

#### 提示

这是题内小标题，仍属于题目。

```go
package main
func main() {}
```

### 会踩的坑

```go
package main
func main() { panic("x") }
```
"""
    items = extract_exercises(note)
    # Only 试一试 is an exercise; the sibling 会踩的坑 block is not extracted.
    assert len(items) == 1
    assert "题内小标题" in items[0].question


def test_non_go_output_fences_are_skipped_but_go_change_kept():
    note = """### 试一试

先看输出，再改变体。

```go
package main
func main() {}
```

运行结果：

```text
旺财
```

```go-change
package main
func main() {}
```
"""
    items = extract_exercises(note)
    assert len(items) == 2
    assert all(ex.language == "go" for ex in items)
    assert items[0].index == 0
    assert items[1].index == 1
    assert items[0].key != items[1].key


def test_section_without_code_is_skipped():
    note = """### 试一试

这一节是概念讨论，没有可提交的代码。
"""
    assert extract_exercises(note) == []


def test_non_exercise_headings_are_not_extracted():
    note = """### 会踩的坑

```go
package main
func main() {}
```
"""
    assert extract_exercises(note) == []


def test_hash_inside_fence_is_not_a_heading_boundary():
    note = """## 练习

```go
// # 这是注释，不是标题
package main
func main() {}
```

题面仍在。
"""
    items = extract_exercises(note)
    assert len(items) == 1
    assert "这是注释" in items[0].code
    assert "题面仍在" in items[0].question


def test_keys_are_stable_for_same_note():
    first = extract_exercises(SECTION_NOTE)
    second = extract_exercises(SECTION_NOTE)
    assert [e.key for e in first] == [e.key for e in second]
    assert all(len(e.key) >= 8 for e in first)


def test_exercise_key_helper():
    assert exercise_key_for("a b\nc") == exercise_key_for("abc")
    assert exercise_key_for("") == ""


def test_display_question_drops_dangling_result_label():
    note = """## 练习

```go
package main
func main() {}
```

运行结果：

```text
{"name":"fengfeng"}
```

- 改这里：把 tag 改成 json:"age,omitempty"。
"""
    ex = extract_exercises(note)[0]
    # Extraction keeps the label; the card must not show it with nothing under it.
    assert "运行结果：" in ex.question
    shown = question_for_display(ex.question)
    assert "运行结果" not in shown
    assert "改这里" in shown


def test_display_question_drops_figures_but_keeps_inline_text():
    question = "![代码](figures/code_04.png)\n\n看这段：\n\n![](figures/run_04.png)\n\n改后运行结果：{\"age\":24}"
    shown = question_for_display(question)
    assert "figures/" not in shown
    assert "看这段" in shown
    assert "改后运行结果：{\"age\":24}" in shown


def test_display_question_is_idempotent_and_keeps_stored_question():
    note = """### 试一试

题面。

```go
package main
func main() {}
```

运行结果：

```text
ok
```
"""
    ex = extract_exercises(note)[0]
    once = question_for_display(ex.question)
    assert question_for_display(once) == once
    assert ex.question == extract_exercises(note)[0].question
