"""Small, Qt-free Windows process helpers shared by runner, self-check and soak tools.

Keeping ctypes prototypes in one place avoids HANDLE truncation and makes the
"is this pid alive" / "how much memory and CPU does it use" checks consistent
across the app and offline scripts.  Importing this module has no side effects.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
from typing import Any

IS_WINDOWS = os.name == "nt"

# CREATE_NO_WINDOW: a console child does not pop a console window.
_CREATE_NO_WINDOW = 0x0800_0000
# STARTF_USESHOWWINDOW + SW_HIDE: hide any window the child itself creates.
_STARTF_USESHOWWINDOW = 0x0000_0001
_SW_HIDE = 0


def hidden_subprocess_kwargs(extra_flags: int = 0) -> dict[str, Any]:
    """Return ``subprocess`` kwargs that keep a child process windowless.

    On Windows this combines ``CREATE_NO_WINDOW`` with a hidden ``STARTUPINFO``
    (``SW_HIDE``) so neither a console flash nor a child-owned window appears.
    ``extra_flags`` are OR-ed into the creation flags (e.g.
    ``CREATE_NEW_PROCESS_GROUP``). The caller still passes
    ``capture_output=True``; input/output are not redirected by this helper.
    Returns an empty dict off Windows.
    """
    if not IS_WINDOWS:
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= _STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = _SW_HIDE
    creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", _CREATE_NO_WINDOW)) | int(extra_flags)
    return {"creationflags": creationflags, "startupinfo": startupinfo}

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_VM_READ = 0x0010
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_WINDOWS_TO_UNIX_EPOCH = 11644473600.0

if IS_WINDOWS:
    from ctypes import wintypes

    class _MemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _psapi = ctypes.WinDLL("psapi", use_last_error=True)

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    _kernel32.GetProcessTimes.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_MemoryCounters),
        wintypes.DWORD,
    ]
    _psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def _filetime_seconds(ft: Any) -> float:
    return ((int(ft.dwHighDateTime) << 32) + int(ft.dwLowDateTime)) / 10_000_000.0


def _empty_metrics(alive: bool, error: str | None = None) -> dict[str, Any]:
    return {
        "alive": alive,
        "rss_mb": 0.0,
        "pagefile_mb": 0.0,
        "cpu_s": 0.0,
        "started_at": 0.0,
        "access_limited": False,
        "error": error,
    }


def process_alive(pid: int | None) -> bool:
    """Return True when *pid* is currently running."""
    if not pid:
        return False
    try:
        target = int(pid)
    except (TypeError, ValueError):
        return False
    if target <= 0:
        return False
    if not IS_WINDOWS:
        try:
            os.kill(target, 0)
            return True
        except OSError:
            return False
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, target)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return int(code.value) == _STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(handle)


def process_metrics(pid: int | None) -> dict[str, Any]:
    """Return alive/rss/pagefile/cpu/start time for *pid*.

    If full query access is denied, falls back to PROCESS_QUERY_LIMITED_INFORMATION
    so the process is still reported alive (with ``access_limited=True``) instead
    of being mistaken for a crash.
    """
    try:
        target = int(pid or 0)
    except (TypeError, ValueError):
        return _empty_metrics(False, "invalid pid")
    if target <= 0:
        return _empty_metrics(False, "invalid pid")
    if not IS_WINDOWS:
        alive = process_alive(target)
        return _empty_metrics(alive, None if alive else "not running")

    access = _PROCESS_QUERY_INFORMATION | _PROCESS_VM_READ | _PROCESS_QUERY_LIMITED_INFORMATION
    handle = _kernel32.OpenProcess(access, False, target)
    limited = False
    if not handle:
        first_error = ctypes.get_last_error()
        if first_error == _ERROR_ACCESS_DENIED:
            handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, target)
            limited = True
        if not handle:
            err = ctypes.get_last_error()
            return _empty_metrics(False, f"OpenProcess 失败（WinError {err}）")
    try:
        code = wintypes.DWORD()
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return _empty_metrics(False, f"GetExitCodeProcess 失败（WinError {ctypes.get_last_error()}）")
        alive = int(code.value) == _STILL_ACTIVE
        metrics = _empty_metrics(alive, None)
        metrics["access_limited"] = limited
        mem = _MemoryCounters()
        mem.cb = ctypes.sizeof(mem)
        if _psapi.GetProcessMemoryInfo(handle, ctypes.byref(mem), mem.cb):
            metrics["rss_mb"] = round(int(mem.WorkingSetSize) / (1024 * 1024), 2)
            metrics["pagefile_mb"] = round(int(mem.PagefileUsage) / (1024 * 1024), 2)
        creation, exit_t, kernel_t, user_t = (wintypes.FILETIME() for _ in range(4))
        if _kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel_t),
            ctypes.byref(user_t),
        ):
            metrics["cpu_s"] = round(_filetime_seconds(kernel_t) + _filetime_seconds(user_t), 3)
            metrics["started_at"] = round(_filetime_seconds(creation) - _WINDOWS_TO_UNIX_EPOCH, 3)
        return metrics
    finally:
        _kernel32.CloseHandle(handle)