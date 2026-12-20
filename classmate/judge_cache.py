"""Process-wide shared cache for model judge verdicts.

The judge model is the slowest part of a practice submission: the same exercise
resubmitted within the TTL must reuse the stored verdict instead of paying another
LLM round trip. The old cache lived on the ``PracticeGrader`` instance, so a new
grader per submission never hit it. This module keeps one locked, TTL-bound,
bounded-size cache across every submission in the process.

Scope fingerprinting keeps two configured models (or two teacher collaborators in
tests) from handing each other verdicts: the key always carries a scope derived
from the teacher's settings when available, otherwise the teacher object itself.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any

_JUDGE_CACHE_TTL_S = 600.0
_JUDGE_CACHE_MAX = 256

_lock = threading.Lock()
_entries: "OrderedDict[str, tuple[float, dict[str, str] | None]]" = OrderedDict()
# One in-flight model call per key: a double-click or two browser tabs sending
# the same submission must not pay two LLM round trips. Waiters block on the
# owner's event and then read the stored verdict.
_inflight: dict[str, threading.Event] = {}


def judge_scope_fingerprint(teacher: Any) -> str:
    """Identity of the teacher whose verdict a cached entry belongs to.

    A real ``Teacher`` exposes its ``settings``; the model/endpoint pair is the
    part that changes which answer the model would give. Duck-typed fakes in tests
    have no settings, so fall back to the object identity instead of pooling two
    different fakes under one scope.
    """
    settings = getattr(teacher, "settings", None)
    if settings is not None:
        return "|".join(
            str(getattr(settings, attr, ""))
            for attr in ("text_model", "llm_base_url", "vision_base_url")
        )
    return f"{type(teacher).__name__}:{id(teacher)}"


def judge_cache_key(
    scope: str,
    question: str,
    code: str,
    stdout: str,
    stderr: str,
    expected_output: str | None,
) -> str:
    digest = hashlib.sha256()
    for part in (scope, question, code, stdout, stderr, expected_output or ""):
        digest.update(str(part).encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()


def lookup_judge(key: str) -> tuple[bool, dict[str, str] | None]:
    """Return ``(hit, verdict)`` for a cache key.

    A hit stores ``None`` the same way a model call returning an unparseable
    answer does; ``hit`` is False only when the key is absent or expired.
    """
    now = time.monotonic()
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            return False, None
        timestamp, verdict = entry
        if now - timestamp > _JUDGE_CACHE_TTL_S:
            _entries.pop(key, None)
            return False, None
        _entries.move_to_end(key)
        return True, verdict


def store_judge(key: str, verdict: dict[str, str] | None) -> None:
    now = time.monotonic()
    with _lock:
        _entries[key] = (now, verdict)
        _entries.move_to_end(key)
        while len(_entries) > _JUDGE_CACHE_MAX:
            _entries.popitem(last=False)


def acquire_judge(key: str) -> tuple[bool, threading.Event]:
    """Claim the right to judge ``key``; waiters get ``(False, event)``."""
    with _lock:
        event = _inflight.get(key)
        if event is None:
            event = threading.Event()
            _inflight[key] = event
            return True, event
        return False, event


def release_judge(key: str, verdict: dict[str, str] | None) -> None:
    """Store the owner's successful verdict and wake every waiter for ``key``.

    ``None`` means the judge call failed or returned an unparseable reply; it
    must not be cached as if it were a valid verdict, otherwise every identical
    submission for the next 10 minutes would skip the model and fail again.
    """
    if verdict is not None:
        store_judge(key, verdict)
    with _lock:
        event = _inflight.pop(key, None)
    if event is not None:
        event.set()


def clear_judge_cache() -> None:
    """Drop every cached verdict. Test/cleanup hook; production never calls this."""
    with _lock:
        _entries.clear()


def judge_cache_size() -> int:
    with _lock:
        return len(_entries)
