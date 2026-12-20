"""Cross-process single-instance guard for the desktop companion.

A second launch of the pet should wake the running pet instead of creating a
second tray icon, window and render loop.  The guard is scoped to the active
data directory so tests and separate profiles can still run independently.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
from typing import Any

_ERROR_ALREADY_EXISTS = 183


def _instance_name(settings: Any, purpose: str) -> str:
    data_dir = getattr(settings, "data_dir", None) or Path.cwd() / "data"
    try:
        resolved = str(Path(data_dir).resolve())
    except OSError:
        resolved = str(data_dir)
    digest = hashlib.sha256(resolved.lower().encode("utf-8")).hexdigest()[:20]
    return f"Local\\ClassMate-{purpose}-{digest}"


class SingleInstance:
    """Held handle for the lifetime of the desktop process."""

    def __init__(
        self,
        *,
        handle: int | None = None,
        lock_fd: int | None = None,
        lock_path: Path | None = None,
    ) -> None:
        self._handle = handle
        self._lock_fd = lock_fd
        self._lock_path = lock_path
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._handle:
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel32.CloseHandle.restype = ctypes.c_int
                kernel32.CloseHandle(ctypes.c_void_p(self._handle))
            except Exception:
                pass
            self._handle = None
        if self._lock_fd is not None:
            try:
                os.close(self._lock_fd)
            except OSError:
                pass
            self._lock_fd = None

    def __enter__(self) -> "SingleInstance":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def acquire_single_instance(settings: Any, *, purpose: str = "desktop") -> SingleInstance | None:
    """Return a held guard, or ``None`` when another instance already owns it."""
    name = _instance_name(settings, purpose)
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            kernel32.CloseHandle(ctypes.c_void_p(handle))
            return None
        return SingleInstance(handle=int(handle))

    # POSIX fallback: advisory lock tied to the process lifetime.
    import fcntl

    data_dir = Path(getattr(settings, "data_dir", None) or Path.cwd() / "data")
    run_dir = data_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    lock_path = run_dir / f"{purpose}.instance.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    try:
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode("ascii"))
    except OSError:
        pass
    return SingleInstance(lock_fd=fd, lock_path=lock_path)