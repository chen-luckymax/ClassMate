"""Detect a video the learner is watching and auto-ingest it via the local API.

The desktop pet already knows the foreground browser title/URL. When the page
is a real video page on a whitelisted site and has no run yet, this module
starts an ingestion job through the existing local API (spawning the hidden
API on demand), so the desktop path stays a thin client of the same backend.

Classification contract
----------------------
``classify_video_url`` inspects the URL path (not just the host) and returns a
``kind`` / ``reason`` verdict. Homepage, search, profile and image-note pages
report ``video=False`` so the controller does not trigger an ingest on them.

Short links (``v.douyin.com``, ``b23.tv``, ``xhslink.com``, ...) are resolved
to their final URL before canonicalisation and key derivation. Resolution
results are cached (success and failure) with a short failure TTL and an
exponential backoff that grows with consecutive failures; the cache is locked
for thread safety and its clock / opener are injectable for tests.

Ingest mode
-----------
The backend accepts ``mode`` in ``{run, quick}``. ``quick`` routes to
``TaskService.start_quick`` / ``Orchestrator.run_quick``: only a short window is
processed (default 3 minutes), Whisper beam size is reduced to 1, and remote
sources download only that section, so it is deliberately lighter than a full
``run``. Short-video platforms (Douyin / Xiaohongshu) are submitted as
``quick``; long-form video platforms keep ``run``. The caller may pass an
explicit ``mode`` to override the helper decision.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

VIDEO_HOSTS = (
    "bilibili.com", "b23.tv", "youtube.com", "youtu.be",
    "douyin.com", "v.douyin.com", "xiaohongshu.com", "xhslink.com",
)

# Short-link hosts that must be expanded to a final URL before classification.
SHORT_LINK_HOSTS = ("v.douyin.com", "b23.tv", "xhslink.com")

_BVID_RE = re.compile(r"BV[0-9A-Za-z]{10}")
_YOUTUBE_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_DOUYIN_RE = re.compile(r"/video/(\d+)")
_XHS_RE = re.compile(r"/(?:explore|discovery/item)/([0-9a-f]{16,32})")

# Platforms whose clips are short-form by default: submit the lightweight
# ``quick`` ingestion mode rather than a full ``run``.
_QUICK_KINDS = {"douyin", "xiaohongshu"}
_ALLOWED_MODES = {"run", "quick"}

# Cache tuning (seconds).
_SUCCESS_TTL = 300.0
_FAILURE_BASE_TTL = 15.0
_FAILURE_TTL_CAP = 300.0
_FAILURE_BACKOFF_FACTOR = 2.0


class IngestResolveError(RuntimeError):
    """Raised when a short link cannot be resolved to a final URL."""


def _host_allowed(host: str, whitelist: list[str]) -> bool:
    host = host.lower().strip(".")
    for entry in whitelist:
        item = str(entry or "").lower().strip().lstrip(".")
        if item and (host == item or host.endswith("." + item)):
            return True
    return False


def _host_matches(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith("." + suffix)


def _is_short_host(host: str) -> bool:
    return any(_host_matches(host, entry) for entry in SHORT_LINK_HOSTS)


# --------------------------------------------------------------------------- #
# Short-link resolution cache
# --------------------------------------------------------------------------- #


@dataclass
class _CacheEntry:
    ok: bool
    value: str
    error: str
    expires_at: float
    fails: int


class ShortLinkResolver:
    """Resolve short links with a short-lived success/failure cache and backoff.

    The lock guards only the cache; the network call runs outside the lock so
    concurrent callers do not serialise behind it. ``clock`` defaults to
    ``time.monotonic`` and ``opener`` defaults to ``urllib.request.urlopen``;
    both are injectable for deterministic tests (no real network).
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] | None = None,
        opener: Callable[..., Any] | None = None,
        success_ttl: float = _SUCCESS_TTL,
        failure_base_ttl: float = _FAILURE_BASE_TTL,
        failure_ttl_cap: float = _FAILURE_TTL_CAP,
        backoff_factor: float = _FAILURE_BACKOFF_FACTOR,
    ) -> None:
        self._clock = clock or time.monotonic
        self._opener = opener or urllib.request.urlopen
        self._success_ttl = float(success_ttl)
        self._failure_base_ttl = float(failure_base_ttl)
        self._failure_ttl_cap = float(failure_ttl_cap)
        self._backoff_factor = float(backoff_factor)
        self._lock = threading.Lock()
        self._cache: dict[str, _CacheEntry] = {}

    def _failure_ttl(self, fails: int) -> float:
        ttl = self._failure_base_ttl * (self._backoff_factor ** max(0, fails - 1))
        return min(ttl, self._failure_ttl_cap)

    def resolve(self, url: str, *, timeout: float = 8.0) -> str:
        now = self._clock()
        with self._lock:
            entry = self._cache.get(url)
            if entry is not None and entry.expires_at > now:
                if entry.ok:
                    return entry.value
                raise IngestResolveError(entry.error)

        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (ClassMate desktop ingest)"},
            )
            with self._opener(request, timeout=timeout) as response:
                response.read(64)
                final = str(getattr(response, "url", "") or url)
            if not final:
                raise IngestResolveError("短链没有返回最终地址")
            value, ok, error = final, True, ""
            fails = 0
        except IngestResolveError:
            raise
        except Exception as exc:  # network / DNS / HTTP errors are cached as failures
            value, ok, error = "", False, f"短链解析失败：{type(exc).__name__}: {exc}"
            fails = (entry.fails + 1) if entry is not None else 1

        now = self._clock()
        ttl = self._success_ttl if ok else self._failure_ttl(fails)
        with self._lock:
            self._cache[url] = _CacheEntry(
                ok=ok, value=value, error=error, expires_at=now + ttl, fails=fails
            )
        if not ok:
            raise IngestResolveError(error)
        return value

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


# Module-level singleton reused by the pure helpers; tests may pass their own
# resolver or replace this singleton with a fresh instance.
_SHORT_LINK_CACHE = ShortLinkResolver()


def _get_cache(cache: ShortLinkResolver | None) -> ShortLinkResolver:
    return cache if cache is not None else _SHORT_LINK_CACHE


def _resolve_short_link(
    url: str,
    *,
    cache: ShortLinkResolver | None = None,
    strict: bool = False,
) -> str:
    """Expand a short link; return the original URL when it is not a short link.

    ``strict=True`` propagates resolution errors; otherwise failures fall back
    to the original URL so canonical/key helpers never raise on a dead short
    link.
    """
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if not _is_short_host(host):
        return url.strip()
    try:
        return _get_cache(cache).resolve(url)
    except Exception:
        if strict:
            raise
        return url.strip()


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #


def _verdict(
    url: str,
    *,
    kind: str,
    video: bool,
    reason: str,
    video_id: str = "",
) -> dict[str, Any]:
    return {
        "url": url,
        "kind": kind,
        "video": video,
        "reason": reason,
        "video_id": video_id,
    }


def _classify_bilibili(parsed: Any) -> dict[str, Any]:
    path = parsed.path.rstrip("/")
    bvid = _BVID_RE.search(path)
    av = re.search(r"/video/av(\d+)", path, re.IGNORECASE)
    if path.startswith("/video/") and (bvid or av):
        video_id = bvid.group(0) if bvid else f"av{av.group(1)}"
        return _verdict(parsed.geturl(), kind="bilibili", video=True,
                        reason="video", video_id=video_id)
    return _verdict(parsed.geturl(), kind="bilibili", video=False,
                    reason="not_video_page")


def _classify_youtube(parsed: Any, host: str) -> dict[str, Any]:
    path = parsed.path.rstrip("/")
    query = parse_qs(parsed.query)
    video_id = ""
    if host == "youtu.be":
        video_id = path.strip("/").split("/")[0]
    elif path in {"/watch", "/watch/"}:
        video_id = (query.get("v") or [""])[0]
    else:
        parts = [part for part in path.split("/") if part]
        if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live", "v"}:
            video_id = parts[1]
    if video_id and _YOUTUBE_RE.fullmatch(video_id):
        return _verdict(parsed.geturl(), kind="youtube", video=True,
                        reason="video", video_id=video_id)
    return _verdict(parsed.geturl(), kind="youtube", video=False,
                    reason="not_video_page")


def _classify_douyin(parsed: Any, host: str) -> dict[str, Any]:
    path = parsed.path.rstrip("/")
    match = _DOUYIN_RE.search(path)
    if match:
        return _verdict(parsed.geturl(), kind="douyin", video=True,
                        reason="video", video_id=match.group(1))
    return _verdict(parsed.geturl(), kind="douyin", video=False,
                    reason="not_video_page")


def _classify_xhs(parsed: Any, host: str) -> dict[str, Any]:
    path = parsed.path.rstrip("/")
    match = _XHS_RE.search(path)
    if match:
        return _verdict(parsed.geturl(), kind="xiaohongshu", video=True,
                        reason="video", video_id=match.group(1))
    return _verdict(parsed.geturl(), kind="xiaohongshu", video=False,
                    reason="not_video_page")


def _classify_direct(url: str) -> dict[str, Any]:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if _host_matches(host, "bilibili.com"):
        return _classify_bilibili(parsed)
    if _host_matches(host, "youtube.com") or host == "youtu.be":
        return _classify_youtube(parsed, host)
    if _host_matches(host, "douyin.com"):
        return _classify_douyin(parsed, host)
    if _host_matches(host, "xiaohongshu.com"):
        return _classify_xhs(parsed, host)
    return _verdict(url, kind="unknown", video=False, reason="unsupported_host")


def classify_video_url(
    url: str,
    *,
    resolve_short: bool = True,
    cache: ShortLinkResolver | None = None,
) -> dict[str, Any]:
    """Classify a URL as a real video page.

    Returns a dict ``{url, kind, video, reason, video_id}``. ``kind`` is one of
    ``bilibili`` / ``youtube`` / ``douyin`` / ``xiaohongshu`` / ``unknown``.
    ``reason`` is a stable code: ``video``, ``not_video_page``,
    ``unsupported_host``, ``short_pending``, ``unresolved_short``.
    """
    raw = str(url or "").strip()
    if not raw.lower().startswith(("http://", "https://")):
        return _verdict(raw, kind="unknown", video=False, reason="unsupported_host")

    host = (urlparse(raw).hostname or "").lower()
    if _is_short_host(host):
        if not resolve_short:
            return _verdict(raw, kind="unknown", video=False, reason="short_pending")
        final = _resolve_short_link(raw, cache=cache, strict=True)
        final_host = (urlparse(final).hostname or "").lower()
        if _is_short_host(final_host):
            return _verdict(final, kind="unknown", video=False, reason="unresolved_short")
        return classify_video_url(final, resolve_short=False, cache=cache)
    return _classify_direct(raw)


def detect_video_url(snapshot: dict[str, Any]) -> str:
    """Return the resolved video URL when the snapshot is a real video page."""
    url = str(snapshot.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return ""
    verdict = classify_video_url(url)
    if not verdict["video"]:
        return ""
    return verdict["url"]


# --------------------------------------------------------------------------- #
# Canonical URL / source key
# --------------------------------------------------------------------------- #


def canonical_url(url: str) -> str:
    """Return a tracking-parameter-free canonical URL for idempotency."""
    resolved = _resolve_short_link(url)
    parsed = urlparse(resolved.strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/") or "/"
    query = parse_qs(parsed.query)

    bvid = _BVID_RE.search(parsed.path) or _BVID_RE.search(parsed.query)
    if bvid:
        page = (query.get("p") or ["1"])[0]
        return f"https://www.bilibili.com/video/{bvid.group(0)}?p={page}"
    if _host_matches(host, "youtube.com") or host == "youtu.be":
        vid = (query.get("v") or [""])[0]
        if not vid and host == "youtu.be":
            vid = path.strip("/").split("/")[0]
        if vid:
            return f"https://www.youtube.com/watch?v={vid}"
    if _host_matches(host, "douyin.com"):
        match = _DOUYIN_RE.search(parsed.path)
        return f"https://www.douyin.com/video/{match.group(1)}" if match else url.split("?", 1)[0]
    if _host_matches(host, "xiaohongshu.com"):
        match = _XHS_RE.search(parsed.path)
        return f"https://www.xiaohongshu.com/explore/{match.group(1)}" if match else url.split("?", 1)[0]
    return url.split("#", 1)[0]


def source_key(url: str) -> str:
    canonical = canonical_url(url)
    digest = hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:20]
    return f"auto:{digest}"


def run_matches_url(run: dict[str, Any], url: str, *, page: int | None = None) -> bool:
    canonical = canonical_url(url)
    candidates = [str(run.get("source_url") or ""), str(run.get("url") or "")]
    target = canonical.lower()
    for candidate in candidates:
        if candidate and canonical_url(candidate).lower() == target:
            return True
    bvid = _BVID_RE.search(canonical)
    if bvid and str(run.get("bvid") or "").lower() == bvid.group(0).lower():
        if page is None or not run.get("page") or int(run.get("page") or 0) == page:
            # Older run records may omit page; prefer a source_url match above.
            return True
    return False


def find_run_for_url(runs: list[dict[str, Any]], url: str) -> dict[str, Any] | None:
    for run in runs:
        if run_matches_url(run, url):
            return run
    return None


def watching_allows_ingest(settings: Any, url: str) -> tuple[bool, str]:
    """Gate short-form (Xiaohongshu) auto-ingest on a real-browser watching frame.

    A text note / home / search page must not trigger an ingest even when the
    URL looks like a video page. Allow only when: the watching snapshot is
    fresh (within the 20s window), the page actually carried a playable video
    (``has_video=True``), and the watching URL canonically matches the current
    page. Any other case fails conservatively: no prompt, no auto ingest.
    """
    from .desktop_runs import read_watching

    watching = read_watching(settings)
    if not watching["fresh"]:
        return False, "watching 缺失或已过期"
    if not watching["has_video"]:
        return False, "页面没有可播放视频"
    if not watching["url"]:
        return False, "watching 缺少页面链接"
    if canonical_url(watching["url"]) != canonical_url(url):
        return False, "页面链接与 watching 记录不匹配"
    return True, "watching 确认页面为视频"


def allowed_by_preferences(settings: Any, url: str) -> tuple[bool, str, str]:
    """Return ``(should_ingest, policy, reason)`` using the existing prefs."""
    try:
        from .library.service import get_preferences

        prefs = get_preferences(settings)
    except Exception:
        prefs = {"auto_ingest_policy": "whitelist_auto",
                 "auto_ingest_whitelist": ["bilibili.com", "b23.tv", "youtube.com", "youtu.be"]}
    policy = str(prefs.get("auto_ingest_policy") or "whitelist_auto")
    whitelist = [str(x) for x in (prefs.get("auto_ingest_whitelist") or [])]
    host = (urlparse(url).hostname or "").lower()
    whitelisted = _host_allowed(host, whitelist)
    if policy == "off":
        return False, policy, "自动接入已关闭"
    if policy == "ask":
        return False, policy, "需要你点一下接入"
    if not whitelisted:
        return False, policy, "这个网站不在自动接入白名单里"
    return True, policy, "白名单自动接入"


# --------------------------------------------------------------------------- #
# Mode decision / ingress plan
# --------------------------------------------------------------------------- #


def decide_ingest_mode(url: str, *, mode: str | None = None) -> str:
    """Pick the backend ingestion mode for ``url``.

    An explicit ``mode`` is validated and wins. Otherwise short-video platforms
    default to the lightweight ``quick`` mode; everything else keeps ``run``.
    """
    if mode is not None:
        clean = str(mode or "").strip().lower()
        if clean not in _ALLOWED_MODES:
            raise ValueError(f"mode 不合法：{mode}")
        return clean
    verdict = classify_video_url(url)
    if verdict["kind"] in _QUICK_KINDS:
        return "quick"
    return "run"


def plan_ingest(
    settings: Any,
    url: str,
    *,
    mode: str | None = None,
) -> dict[str, Any]:
    """Build the ingress plan the controller can show (status / cooldown).

    The plan carries ``url`` (canonical), ``kind``, ``reason``, ``mode`` and the
    preference verdict. Classification / resolution errors propagate as
    ``RuntimeError`` / :class:`IngestResolveError` for the controller to turn
    into a status state; nothing is swallowed here.
    """
    verdict = classify_video_url(url)
    canonical = canonical_url(url)
    decided_mode = mode or decide_ingest_mode(url)
    allowed, policy, policy_reason = allowed_by_preferences(settings, canonical)
    return {
        "url": canonical,
        "raw_url": url,
        "kind": verdict["kind"],
        "video": verdict["video"],
        "reason": verdict["reason"],
        "video_id": verdict["video_id"],
        "mode": decided_mode,
        "allowed": allowed,
        "policy": policy,
        "policy_reason": policy_reason,
    }


# --------------------------------------------------------------------------- #
# API submission
# --------------------------------------------------------------------------- #


def _request_json(url: str, *, token: str, method: str = "GET", payload: dict[str, Any] | None = None,
                  timeout: float = 10.0) -> dict[str, Any]:
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("X-ClassMate-Token", token)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def submit_auto_ingest(
    settings: Any,
    url: str,
    *,
    mode: str | None = None,
    scenario: str = "general",
) -> dict[str, Any]:
    """Spawn/reuse the hidden API and enqueue one idempotent ingestion job.

    Auto-ingest cannot know the video's subject, so it defaults to ``general``
    (subject-neutral notes/practice) instead of forcing the Go course template.
    The web import drawer lets the learner pick ``Go 编程课`` explicitly.
    The idempotency key is derived from the canonical source so a repeated
    foreground check never creates a duplicate job. The returned dict keeps the
    legacy ``job_id`` / ``status`` / ``base`` keys and adds ``mode`` / ``kind`` /
    ``url`` / ``reason`` for controller status display.
    """
    from .api import load_api_token
    from .launcher import ensure_api_running

    plan = plan_ingest(settings, url, mode=mode)
    ready, base = ensure_api_running(settings)
    if not ready:
        raise RuntimeError("本地服务没启动起来")
    token = load_api_token(settings)
    canonical = plan["url"]
    key = source_key(canonical)
    job = _request_json(
        f"{base.rstrip('/')}/api/v1/ingestions",
        token=token,
        method="POST",
        payload={
            "source": canonical,
            "mode": plan["mode"],
            "scenario": scenario,
            "idempotency_key": key,
        },
        timeout=15.0,
    )
    return {
        "job_id": str(job.get("id") or ""),
        "status": str(job.get("status") or ""),
        "base": base,
        "mode": plan["mode"],
        "kind": plan["kind"],
        "scenario": scenario,
        "url": canonical,
        "reason": plan["reason"],
    }


def watch_ingest(settings: Any, base: str, job_id: str, url: str, timeout: float = 1800.0) -> dict[str, Any]:
    """Poll a job until it succeeds/fails; return ``run_id`` when available."""
    from .api import load_api_token

    token = load_api_token(settings)
    deadline = time.monotonic() + max(5.0, timeout)
    while time.monotonic() < deadline:
        job = _request_json(f"{base.rstrip('/')}/api/v1/jobs/{job_id}", token=token, timeout=8.0)
        status = str(job.get("status") or "")
        if status == "succeeded":
            result = job.get("result") if isinstance(job.get("result"), dict) else {}
            run_id = str(result.get("run_id") or "")
            return {"ok": True, "run_id": run_id, "job_id": job_id, "url": url}
        if status in {"failed", "cancelled"}:
            error = job.get("error") if isinstance(job.get("error"), dict) else {}
            message = str(error.get("message") or error.get("detail") or status)
            return {"ok": False, "job_id": job_id, "url": url, "error": message}
        time.sleep(2.5)
    return {"ok": False, "job_id": job_id, "url": url, "error": "整理超时了"}
