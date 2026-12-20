"""P6.2 desktop UI self-check: render the four P6.2 screenshots and record geometry.

Produces under ``artifacts/self-check/latest/``:
  * ``p62-quiz-q2-unchecked.png``  Q1 选 B 后翻到 Q2，所有选项未选中
  * ``p62-focus-loading-cancel.png`` 识别中状态 + 取消按钮
  * ``p62-practice-full.png`` 长结果完整展开、无内部滚动、外层单滚动
  * ``p62-practice-expanded.png`` 放大写代码编辑视图

The script does not move the mouse or call any cursor-positioning API. It reads
real widget geometry and writes a machine-readable report to
``p62-desktop-ui.json``.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"

NOTE = """# Go 结构体

## 练习 一

- 改这里：把输出改成 `one`。

```go
package main

func main() {
\tfmt.Println("hello")
}
```
"""

LONG_RESULT = (
    "运行通过了。\n\n"
    "这一题的关键是把切片当成视图：它本身不存数据，只指向底层数组里的一段。"
    "下面这几点在改动和复习时都要留意：\n"
    "1. 切片长度和容量是两回事，长度是当前能读到的元素个数，容量是底层数组还能装多少。\n"
    "2. 追加元素超过容量时，Go 会另找一块更大的底层数组并复制过去，原来的切片不会自动跟着变。\n"
    "3. 多个切片指向同一块底层数组时，改其中一个可能影响另一个，传参时要留意共享。\n"
    "4. 想保留原始切片就先复制一份，再在副本上追加或修改，避免把上一轮的草稿带进去。\n\n"
    "下一步：把刚才改对的这段在笔记里标成已掌握，下次错题复习就不会再重复推给你。"
)


def _quiz_questions():
    from classmate.structured_quiz import StructuredQuestion

    options = ("切片", "结构体", "指针", "接口")
    common = {
        "title": "小测",
        "options": options,
        "answer_index": 0,
        "answer_text": "切片",
        "explanation": "切片是视图。",
        "source_anchor": "结构体小节",
        "certainty": "confirmed",
    }
    return [
        StructuredQuestion(key="q1", kind="concept", prompt="切片按顺序存取一组同类型元素。", **common),
        StructuredQuestion(key="q2", kind="concept", prompt="map 用来按键查找值。", **common),
    ]


def main() -> int:
    from PySide6.QtWidgets import QApplication, QScrollArea

    from classmate import pet_controller, segment_help, tutor
    from classmate.config import Settings
    from classmate.pet_app import PetApp
    from classmate.pet_practice_editor import CodeZoomDialog

    tutor.answer_question = lambda *a, **k: "ok"
    segment_help.segment_window = lambda work_dir, t: {
        "ok": True, "start": 60.0, "end": 120.0, "title": "x"
    }
    pet_controller.capture_foreground = lambda: {}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(["p62-desktop-ui"])

    report: dict = {"screenshots": {}, "assertions": {}}

    with tempfile.TemporaryDirectory(prefix="classmate_p62_") as tmp:
        settings = Settings(data_dir=Path(tmp) / "data")
        folder = settings.data_dir / "videos" / "demo"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "timeline.json").write_text(
            '{"title":"Go 结构体","duration":600,"source_url":""}', encoding="utf-8"
        )
        (folder / "run.json").write_text(
            '{"status":"done","source":"demo"}', encoding="utf-8"
        )
        (folder / "note.md").write_text(NOTE, encoding="utf-8")

        pa = PetApp(settings, hotkey_spec="", hidden=True)
        pa.controller.refresh()
        pa.show_card()
        app.processEvents()
        card = pa.card

        # -- 1. quiz: Q1 pick B, flip to Q2, every option off -----------------
        quiz = card.quiz_page
        quiz._questions = _quiz_questions()
        quiz._show_current()
        app.processEvents()
        quiz.option_btns[1].setChecked(True)
        q1_checked = [radio.isChecked() for radio in quiz.option_btns]
        quiz.next_btn.click()
        app.processEvents()
        q2_checked = [radio.isChecked() for radio in quiz.option_btns]
        assert any(q1_checked), "Q1 selection was not retained"
        assert not any(q2_checked), "Q2 inherited a checked option from Q1"
        quiz.grab().save(str(OUT_DIR / "p62-quiz-q2-unchecked.png"))
        report["screenshots"]["quiz_q2_unchecked"] = "p62-quiz-q2-unchecked.png"
        report["assertions"]["quiz_q2_all_unchecked"] = True

        # -- 2. focus loading state + cancel button ---------------------------
        loading_state = {
            "pending": {
                "status": "loading",
                "loading_text": "正在识别… 请稍等",
                "content": "",
                "focus_error": "",
                "options": [],
            },
            "flow": None,
            "action": None,
        }
        card.controller.focus_ui_state = lambda: loading_state  # type: ignore[attr-defined]
        card.refresh_focus_ui()
        app.processEvents()
        loading_text = card.focus_loading_label.text()
        editor_enabled = card.focus_editor.isEnabled()
        cancel_visible = not card.focus_cancel_btn.isHidden()
        assert "正在识别" in loading_text
        assert editor_enabled is False
        assert cancel_visible
        card.grab().save(str(OUT_DIR / "p62-focus-loading-cancel.png"))
        report["screenshots"]["focus_loading_cancel"] = "p62-focus-loading-cancel.png"
        report["assertions"]["focus_loading"] = {
            "label": loading_text,
            "editor_enabled": editor_enabled,
            "cancel_visible": cancel_visible,
        }

        # -- 3. practice full: long result expanded, no internal scroll ------
        pa.show_practice()
        app.processEvents()
        card.practice_result.setPlainText(LONG_RESULT)
        card._fit_practice_result()
        app.processEvents()
        result_max = card.practice_result.verticalScrollBar().maximum()
        result_height = card.practice_result.height()
        code_height = card.practice_code.height()
        outer_scroll = isinstance(card.practice_scroll, QScrollArea)
        assert result_max == 0, "result box opened an internal scrollbar"
        assert result_height >= 28
        assert code_height >= 120
        card.grab().save(str(OUT_DIR / "p62-practice-full.png"))
        report["screenshots"]["practice_full"] = "p62-practice-full.png"
        report["assertions"]["practice_full"] = {
            "result_internal_scroll_max": result_max,
            "result_height": result_height,
            "code_height": code_height,
            "outer_scroll_area": outer_scroll,
        }

        # -- 4. zoom code editor --------------------------------------------
        zoom = CodeZoomDialog("package main\nfunc main() {\n\t_ = 1\n}\n", card)
        zoom.editor.setPlainText("package main\nfunc main() {\n\tfmt.Println(\"zoom\")\n}\n")
        app.processEvents()
        zoom.grab().save(str(OUT_DIR / "p62-practice-expanded.png"))
        report["screenshots"]["practice_expanded"] = "p62-practice-expanded.png"
        report["assertions"]["zoom_editor"] = {
            "width": zoom.width(),
            "height": zoom.height(),
            "round_trip": "zoom" in zoom.code(),
        }

        pa.shutdown()
        app.processEvents()

    report["note"] = "No real mouse movement; geometry read from live Qt widgets."
    (OUT_DIR / "p62-desktop-ui.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
