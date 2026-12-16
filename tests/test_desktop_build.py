"""The floating window is assembled from regions; the order is the layout.

`FloatingAssistant.__init__` also starts a global hotkey listener, so the test
builds the widget regions on a bare instance instead of constructing the class.
"""

import pytest

from classmate.desktop import FloatingAssistant


def test_window_regions_assemble_a_full_window(tk_root):
    tk = pytest.importorskip("tkinter")
    win = object.__new__(FloatingAssistant)
    win.tk = tk
    win.root = tk_root
    win._build()

    assert win.header.winfo_manager() == "pack"
    assert win.target_var.get() == "正在识别当前窗口…"
    assert win.meta_var.get() == ""
    assert win.time_var.get() == "00:00"
    assert win.time_entry.cget("width") == 8
    assert win.question.cget("width") == 1
    assert win.question.get() == "这一段哪里没懂？直接问…"
    assert win.send_btn.cget("text") == "发送"
    assert win.voice_btn.cget("text") == "语音"
    assert [str(btn.cget("text")) for btn in win.quick_btns] == ["说人话", "举个例子", "为什么？", "有什么坑？"]
    # 空窗时也保持可按：点下去会给出引导/打开网页，而不是看起来能点却永远灰着。
    assert str(win.help_btn.cget("state")) == "normal"
    assert str(win.open_btn.cget("state")) == "normal"
    assert str(win.switch_btn.cget("state")) == "normal"
    assert str(win.practice_btn.cget("state")) == "normal"
    assert win.practice_btn.winfo_manager() == "pack"
    assert win.build_btn.winfo_manager() == ""
    assert str(win.answer.cget("state")) == "disabled"
    assert win.status_var.get() == "按 Ctrl+Alt+C 呼出 / 收起"
