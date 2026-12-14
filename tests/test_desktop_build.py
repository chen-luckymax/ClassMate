"""The floating window is assembled from regions; the order is the layout.

`FloatingAssistant.__init__` also starts a global hotkey listener, so the test
builds the widget regions on a bare instance instead of constructing the class.
"""

import pytest

from classmate.desktop import FloatingAssistant


def test_window_regions_assemble_a_full_window():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display for Tk")
    root.withdraw()
    try:
        win = object.__new__(FloatingAssistant)
        win.tk = tk
        win.root = root
        win._build()

        assert win.header.winfo_manager() == "pack"
        assert win.target_var.get() == "正在识别当前窗口…"
        assert win.meta_var.get() == ""
        assert win.time_var.get() == "00:00"
        assert win.time_entry.cget("width") == 8
        assert win.question.cget("width") == 1
        assert win.question.get() == "想问什么（可不填）"
        assert str(win.help_btn.cget("state")) == "disabled"
        assert str(win.open_btn.cget("state")) == "disabled"
        assert win.build_btn.winfo_manager() == ""
        assert str(win.answer.cget("state")) == "disabled"
        assert win.status_var.get() == "按 Ctrl+Alt+C 呼出 / 收起"
    finally:
        root.destroy()
