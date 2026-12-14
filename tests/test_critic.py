from classmate.critic import check_code_blocks, check_errors_are_real, check_images


def test_code_blocks_python_and_go():
    md = """```python
x = 1
print(x)
```

```go
package main
import "fmt"
func main() { fmt.Println("ok") }
```
"""
    ok, detail = check_code_blocks(md)
    assert ok is True, detail


def test_code_blocks_bad_python():
    ok, detail = check_code_blocks("```python\ndef broken(:\n    pass\n```")
    assert ok is False
    assert "python" in detail


def test_errors_must_be_grounded():
    md = """**会踩的坑**
```text
panic: index out of range
```
原因：越界。改法：检查下标。
"""
    ok, _ = check_errors_are_real(md, "字幕里说过 panic: index out of range")
    assert ok is True
    ok, _ = check_errors_are_real(md, "字幕里没有这个报错")
    assert ok is False


def test_image_path_must_be_approved():
    md = "![05:32 数组下标](images/approved_0532_01.jpg)"
    frames = [{"markdown_path": "images/approved_0532_01.jpg", "caption_hint": "数组下标示例", "reason": "OCR 识别到数组", "ocr_text": "a[0]"}]
    ok, _ = check_images(md, frames)
    assert ok is True
    ok, _ = check_images("![x](images/not_approved.jpg)", frames)
    assert ok is False
