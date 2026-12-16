"""Shared fixtures.

``tk_root`` keeps one real Tk root for the whole pytest process. Tcl/Tk on
Windows gets flaky when a process creates and destroys several ``tk.Tk()``
roots in a row ("invalid command name tcl_findLibrary"), so every Tk test
attaches its widgets to this one hidden root and the fixture removes them
afterwards.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def _session_tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display for Tk")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


@pytest.fixture
def tk_root(_session_tk_root):
    yield _session_tk_root
    for child in list(_session_tk_root.winfo_children()):
        try:
            child.destroy()
        except Exception:
            pass