"""Real evidence check for P2b desktop focus OCR (no subtitles / unmatched text).

Run from the repo root with the project venv:

    .venv/Scripts/python.exe scripts/desktop_focus_ocr_check.py

The check uses a temporary data dir (production install is never touched), the
real ``screen_ocr`` pipeline and a real ``TutorService`` wired to an in-process
fake LLM transport (no network), plus offscreen ``PetCard`` / ``PetController``.

Evidence written to ``artifacts/self-check/latest/``:

- ``desktop-focus-ocr.png`` : offscreen card capture in the focus panel state.
- ``desktop-focus-ocr.json``: OCR measured data, request summary, assertions.
- ``desktop-focus-ocr.md``  : human-readable report and uncovered items.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"

from classmate import tutor  # noqa: E402
from classmate.code_image import render_code_image  # noqa: E402
from classmate.config import Settings  # noqa: E402
from classmate.core import Database  # noqa: E402
from classmate.pet_card import AskCard  # noqa: E402
from classmate.pet_controller import PetController  # noqa: E402
from classmate.screen_ocr import ocr_image_file  # noqa: E402
from classmate.tutor import TutorService  # noqa: E402

CODE_SNIPPET = """package main

import "fmt"

// add 返回 l 与 r 的和；注意 l/1、O/0 容易看混
func add(l, r int) int {
    return l + r
}
"""

REFUSAL_MARKERS = ("不能装懂", "没找到证据", "没找到和", "不能回答这个")


def _has_refusal(answer: str) -> str:
    for marker in REFUSAL_MARKERS:
        if marker in answer:
            return marker
    return ""


def _make_run(data_dir: Path, run_id: str, title: str) -> Path:
    folder = data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": title, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n函数封装行为，先记签名。\n", encoding="utf-8")
    return folder


def _render_code_image(out_dir: Path) -> Path:
    image_path = out_dir / "focus_code.png"
    render_code_image(
        CODE_SNIPPET,
        image_path,
        title="focus.go",
        language="go",
        font_size=22,
    )
    return image_path


def _render_blank_image(out_dir: Path) -> Path:
    from PIL import Image

    blank_path = out_dir / "focus_blank.png"
    Image.new("RGB", (480, 160), (255, 255, 255)).save(blank_path)
    return blank_path


def _tutor_focus_check(db: Database, ocr_text: str) -> dict[str, Any]:
    """Real TutorService: focus snippet with empty cues, fake LLM transport."""
    prompts: list[str] = []

    def generator(prompt: str) -> str:
        prompts.append(prompt)
        return f"圈出的「{ocr_text}」这段，先对照字面本身讲：这是学生指给我看的代码片段。"

    ctx = {
        "kind": "code",
        "content": ocr_text,
        "timecode": "00:05",
        "section": "函数",
        "before_after": {"before": [], "after": []},
    }
    question = "这段在干嘛？"
    out = TutorService(db, generator=generator).explain(
        question,
        media_id="run_nocue",
        concept="",
        focus_context=ctx,
        level="L1",
        strategy="what",
        source_kind="screen",
    )
    prompt = prompts[0] if prompts else ""
    assertions = {
        "prompt_contains_focus_text": ocr_text in prompt,
        "prompt_contains_question": question in prompt,
        "answer_references_focus": ocr_text in out["answer"],
        "source_kind_screen": out["source_kind"] == "screen",
        "no_refusal": not _has_refusal(out["answer"]),
        "grounded": bool(out["grounded"]),
    }
    return {
        "question": question,
        "prompt_summary": prompt[:600],
        "answer": out["answer"],
        "source_kind": out["source_kind"],
        "grounded": bool(out["grounded"]),
        "mode": out["mode"],
        "degraded": bool(out["degraded"]),
        "assertions": assertions,
    }


def _tutor_failure_fallback_check(db: Database, ocr_text: str) -> dict[str, Any]:
    """Model unavailable / raises: fallback must stay readable, not refuse."""

    def broken(_prompt: str) -> str:
        raise RuntimeError("模型不可用")

    out = TutorService(db, generator=broken).explain(
        "这段在干嘛？",
        media_id="run_nocue",
        focus_text=ocr_text,
        source_kind="screen",
    )
    return {
        "answer": out["answer"],
        "degraded": bool(out["degraded"]),
        "source_kind": out["source_kind"],
        "answer_references_focus": ocr_text in out["answer"],
        "no_refusal": not _has_refusal(out["answer"]),
    }


class _FakeTutor:
    """In-process tutor stub capturing kwargs for the controller UI check."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def answer_question(self, _settings: Any, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        meta = kwargs.get("meta_out")
        if isinstance(meta, dict):
            meta.update(
                {
                    "explanation_id": "exp-1",
                    "concept": "函数",
                    "media_id": "demo",
                    "grounded": True,
                }
            )
        return "按圈出内容讲清楚了。"


def _wait_idle(controller: PetController, timeout: float = 4.0) -> None:
    deadline = time.time() + timeout
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    while controller.busy and time.time() < deadline:
        if app is not None:
            app.processEvents()
        time.sleep(0.02)
    if app is not None:
        app.processEvents()


def _ui_focus_check(settings: Settings, ocr_text: str) -> dict[str, Any]:
    controller = PetController(settings, hotkey_spec="")
    folder = _make_run(settings.data_dir, "demo", "Go 函数")
    controller.select_manual(
        {"run_id": "demo", "title": "Go 函数", "work_dir": str(folder)}
    )
    fake = _FakeTutor()
    tutor.answer_question = fake.answer_question  # type: ignore[attr-defined]
    tutor.note_markdown = lambda _dir: "# 笔记\n函数"  # type: ignore[attr-defined]

    card = AskCard(controller)
    card.focusTextEdited.connect(controller.update_pending_focus_text)
    card.strategyRequested.connect(controller.ask_strategy)
    card.levelActionRequested.connect(controller.focus_action)
    retried: list[bool] = []
    card.focusRetryRequested.connect(lambda: retried.append(True))

    controller.present_focus(ocr_text, source_kind="screen")
    card.refresh_focus_ui()
    shown = card.focus_editor.text()

    edited = "证据脚本里手动改过的求和片段"
    card.focus_editor.setText(edited)
    card._commit_focus_text()
    pending_content = (controller.pending_focus or {}).get("context", {}).get("content")

    retry_btn = card.strategy_box.itemAt(card.strategy_box.count() - 1).widget()
    retry_btn.click()

    controller.ask_strategy("what")
    _wait_idle(controller)
    strategy_used = fake.calls[-1]["focus_context"]["content"] if fake.calls else ""
    controller.focus_action("simplify")
    _wait_idle(controller)
    ladder_used = fake.calls[-1]["focus_context"]["content"] if fake.calls else ""

    # Error state: OCR failure must show a readable message, no empty question.
    controller._on_focus_ocr("", "截图花了，没看清")
    card.refresh_focus_ui()
    state = controller.focus_ui_state()
    pending = state.get("pending") or {}
    error_state = {
        "status": pending.get("status"),
        "message": pending.get("focus_error"),
        "editor_enabled": card.focus_editor.isEnabled(),
        "strategy_buttons": len(card._strategy_btns),
        "retry_available": not card.focus_error_label.isHidden(),
        "strategy_rejected": controller.ask_strategy("what") is False,
    }

    card.grab().save(str(OUT_DIR / "desktop-focus-ocr.png"))

    return {
        "shown_text": shown,
        "edited_text": edited,
        "pending_after_edit": pending_content,
        "strategy_used_edited": strategy_used == edited,
        "ladder_used_edited": ladder_used == edited,
        "retry_fired": retried == [True],
        "error_state": error_state,
    }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["focus-ocr-check"])
    result: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "platform": os.environ.get("QT_QPA_PLATFORM", "offscreen"),
        "ocr": {},
        "tutor": {},
        "tutor_failure_fallback": {},
        "ui": {},
        "uncovered": [],
        "ok": False,
    }

    with tempfile.TemporaryDirectory(prefix="classmate-focus-ocr-") as tmp:
        tmp_path = Path(tmp)
        settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
        db = Database(settings.data_dir / "classmate.db")
        assert db.initialize() == Database.supported_version()

        code_image = _render_code_image(tmp_path)
        started = time.perf_counter()
        ocr_text, ocr_error = ocr_image_file(code_image)
        ocr_elapsed = round(time.perf_counter() - started, 3)
        result["ocr"] = {
            "image": str(code_image),
            "elapsed_s": ocr_elapsed,
            "text": ocr_text,
            "error": ocr_error,
            "lines": [line for line in ocr_text.splitlines() if line.strip()],
        }

        blank_image = _render_blank_image(tmp_path)
        blank_text, blank_error = ocr_image_file(blank_image)
        result["ocr"]["blank"] = {"text": blank_text, "error": blank_error}

        focus_text = ocr_text.strip() or "（OCR 未识别出文字，按兜底流程记录）"
        result["tutor"] = _tutor_focus_check(db, focus_text)
        result["tutor_failure_fallback"] = _tutor_failure_fallback_check(db, focus_text)
        result["ui"] = _ui_focus_check(settings, focus_text)

    tutor_ok = all(result["tutor"]["assertions"].values())
    fallback_ok = (
        result["tutor_failure_fallback"]["no_refusal"]
        and result["tutor_failure_fallback"]["answer_references_focus"]
    )
    ui = result["ui"]
    ui_ok = (
        ui["pending_after_edit"] == ui["edited_text"]
        and ui["strategy_used_edited"]
        and ui["ladder_used_edited"]
        and ui["retry_fired"]
        and ui["error_state"]["status"] == "error"
        and ui["error_state"]["strategy_rejected"]
        and ui["error_state"]["retry_available"]
    )
    result["ok"] = tutor_ok and fallback_ok and ui_ok
    result["uncovered"] = [
        "真机多显示器/高 DPI 框选坐标未在本脚本内复核；offscreen 只验证状态与信号。",
        "OCR 对 l/1/O/0 与中文注释的真实识别率依赖本机模型；脚本记录原始识别文本，不做纠错。",
        "真实 LLM 联网回答未调用；模型路径用假 transport 捕获 prompt 与断言。",
    ]

    (OUT_DIR / "desktop-focus-ocr.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "desktop-focus-ocr.md").write_text(_render_markdown(result), encoding="utf-8")
    print(json.dumps({"ok": result["ok"], "evidence": str(OUT_DIR)}, ensure_ascii=False))
    return 0 if result["ok"] else 1


def _render_markdown(result: dict[str, Any]) -> str:
    ocr = result["ocr"]
    tutor_out = result["tutor"]
    fallback = result["tutor_failure_fallback"]
    ui = result["ui"]
    error_state = ui["error_state"]
    lines = [
        "# P2b 桌面端指哪问 OCR 焦点自检",
        "",
        f"- 生成时间：{result['generated_at']}",
        f"- 平台：{result['platform']}",
        f"- 结论：{'通过' if result['ok'] else '未通过'}",
        "",
        "## OCR 实测",
        "",
        f"- 图片：`{ocr['image']}`",
        f"- 耗时：{ocr['elapsed_s']} s",
        f"- 识别文本：",
        "",
    ]
    for line in ocr["lines"]:
        lines.append(f"  - {line}")
    lines += [
        "",
        f"- 错误：{ocr['error'] or '（无）'}",
        "",
        "## TutorService（无字幕 / 锚点为空）",
        "",
        f"- 问题：{tutor_out['question']}",
        f"- source_kind：{tutor_out['source_kind']}",
        f"- mode / degraded：{tutor_out['mode']} / {tutor_out['degraded']}",
        f"- prompt 含所圈文字：{tutor_out['assertions']['prompt_contains_focus_text']}",
        f"- prompt 含问题：{tutor_out['assertions']['prompt_contains_question']}",
        f"- 回答引用所圈内容：{tutor_out['assertions']['answer_references_focus']}",
        f"- 未出现证据拒答：{tutor_out['assertions']['no_refusal']}",
        "",
        "### 模型失败兜底",
        "",
        f"- 回答引用所圈内容：{fallback['answer_references_focus']}",
        f"- 未出现证据拒答：{fallback['no_refusal']}",
        f"- degraded：{fallback['degraded']}",
        "",
        "## 卡片 / 控制器（offscreen）",
        "",
        f"- 面板显示文本：{ui['shown_text']}",
        f"- 编辑后 pending 文本：{ui['pending_after_edit']}",
        f"- 策略提问使用修改后文本：{ui['strategy_used_edited']}",
        f"- 升级提问使用修改后文本：{ui['ladder_used_edited']}",
        f"- 重圈信号触发：{ui['retry_fired']}",
        f"- 失败态：status={error_state['status']}，提示={error_state['message']}，"
        f"编辑器可用={error_state['editor_enabled']}，策略按钮={error_state['strategy_buttons']}，"
        f"重圈可用={error_state['retry_available']}，空问题被拒={error_state['strategy_rejected']}",
        "",
        "## 未覆盖项",
        "",
    ]
    for item in result["uncovered"]:
        lines.append(f"- {item}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
