"""Shared fixtures.

``tk_root`` keeps one real Tk root for the whole pytest process. Tcl/Tk on
Windows gets flaky when a process creates and destroys several ``tk.Tk()``
roots in a row ("invalid command name tcl_findLibrary"), so every Tk test
attaches its widgets to this one hidden root and the fixture removes them
afterwards.
"""

from __future__ import annotations

import gc
import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def _sanitize_proxy_env():
    """Windows shells can expose bare IPv6 NO_PROXY entries (``::1``) that
    httpx's URLPattern parser rejects before any test client is created.
    Keep the IPv4/local entries and drop only those malformed IPv6 literals."""
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if not raw:
            continue
        parts = [part.strip() for part in raw.split(",") if part.strip() and part.strip().count(":") <= 1]
        os.environ[key] = ",".join(parts)
    yield


@pytest.fixture(autouse=True)
def _disable_asr_worker_spawn(monkeypatch):
    """Tests never boot the persistent Whisper child; ASR paths fall back in-process.

    Worker-side short-audio behaviour is covered by direct ``ASRWorker`` tests,
    which do not go through ``ensure_worker``.
    """
    from classmate import asr_worker

    monkeypatch.setattr(asr_worker, "ensure_worker", lambda settings: "")


@pytest.fixture(autouse=True)
def _clear_practice_shared_state():
    """Drop the process-wide judge cache and pooled LLM clients between tests.

    Both are shared singletons; without clearing them one test's FakeTeacher
    verdict or FakeClient would leak into the next test's assertions.
    """
    from classmate import llm as llm_module
    from classmate.judge_cache import clear_judge_cache

    def _reset() -> None:
        clear_judge_cache()
        llm_module.close_shared_clients()

    _reset()
    yield
    _reset()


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
    # Tk 图片（ImageTk.PhotoImage）的 __del__ 必须在主线程执行；否则残留对象
    # 会在后面的后台线程里被 GC 触发 Tcl 调用，导致线程卡死。
    gc.collect()