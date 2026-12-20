"""Tests for desktop video URL detection, short-link resolution and ingest plan.

All network access is monkeypatched: the short-link resolver takes an injectable
opener/clock, and submission patches the launcher/token helpers and the JSON
request helper. No real HTTP request is made.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import urllib.error

import pytest

from classmate import desktop_ingest
from classmate.desktop_ingest import ShortLinkResolver


class _FakeResponse:
    def __init__(self, url: str):
        self.url = url

    def read(self, n: int = -1) -> bytes:
        return b""

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def _fake_opener(final_url: str):
    return lambda request, timeout=8: _FakeResponse(final_url)


def _failing_opener(exc: Exception = urllib.error.URLError("boom")):
    def opener(request, timeout=8):
        raise exc
    return opener


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #


VIDEO_PAGES = [
    ("https://www.douyin.com/video/7412345678901234567", "douyin"),
    ("https://v.douyin.com/iABCdefg", "douyin"),  # short link resolved below
    ("https://www.xiaohongshu.com/explore/65a1b2c3d4e5f607080912345", "xiaohongshu"),
    ("https://www.xiaohongshu.com/discovery/item/65a1b2c3d4e5f607080912345", "xiaohongshu"),
    ("https://www.bilibili.com/video/BV14Cetz4E43?p=17", "bilibili"),
    ("https://www.bilibili.com/video/av123456", "bilibili"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
    ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "youtube"),
    ("https://youtu.be/dQw4w9WgXcQ", "youtube"),
]


@pytest.mark.parametrize("url,kind", VIDEO_PAGES)
def test_classify_recognizes_real_video_pages(url: str, kind: str) -> None:
    if "v.douyin.com" in url:
        cache = ShortLinkResolver(opener=_fake_opener("https://www.douyin.com/video/7412345678901234567"))
        verdict = desktop_ingest.classify_video_url(url, cache=cache)
    else:
        verdict = desktop_ingest.classify_video_url(url)
    assert verdict["video"] is True
    assert verdict["kind"] == kind
    assert verdict["reason"] == "video"


NON_VIDEO_PAGES = [
    # Douyin: note / home / search / profile
    "https://www.douyin.com/note/7412345678901234567",
    "https://www.douyin.com/",
    "https://www.douyin.com/search/foo",
    "https://www.douyin.com/user/abc123",
    # Xiaohongshu: search / profile / home
    "https://www.xiaohongshu.com/search_result?keyword=foo",
    "https://www.xiaohongshu.com/user/profile/abc123",
    "https://www.xiaohongshu.com/",
    # Bilibili: home / search / space
    "https://www.bilibili.com/",
    "https://search.bilibili.com/all?keyword=foo",
    "https://space.bilibili.com/123456",
    # YouTube: home / search / channel
    "https://www.youtube.com/",
    "https://www.youtube.com/results?search_query=foo",
    "https://www.youtube.com/@channel",
]


@pytest.mark.parametrize("url", NON_VIDEO_PAGES)
def test_classify_rejects_home_search_profile_and_notes(url: str) -> None:
    verdict = desktop_ingest.classify_video_url(url)
    assert verdict["video"] is False
    assert verdict["reason"] == "not_video_page"


def test_classify_unknown_scheme_and_host() -> None:
    assert desktop_ingest.classify_video_url("ftp://example.com/video/1")["video"] is False
    assert desktop_ingest.classify_video_url("https://example.com/watch?v=1")["video"] is False
    assert desktop_ingest.detect_video_url({"url": "https://example.com"}) == ""


# --------------------------------------------------------------------------- #
# Short-link resolution: cache + backoff
# --------------------------------------------------------------------------- #


def test_short_link_resolves_and_caches_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def counting_opener(request, timeout=8):
        calls["n"] += 1
        return _FakeResponse("https://www.bilibili.com/video/BV14Cetz4E43?p=17")

    cache = ShortLinkResolver(opener=counting_opener)
    monkeypatch.setattr(desktop_ingest, "_SHORT_LINK_CACHE", cache)

    first = desktop_ingest.classify_video_url("https://b23.tv/abc123", cache=cache)
    second = desktop_ingest.classify_video_url("https://b23.tv/abc123", cache=cache)
    assert first["video"] is True
    assert first["kind"] == "bilibili"
    assert second["url"] == first["url"]
    assert calls["n"] == 1  # second hit served from cache


def test_short_link_failure_cached_and_retries_after_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    now = {"t": 1000.0}
    calls = {"n": 0}

    def failing_opener(request, timeout=8):
        calls["n"] += 1
        raise urllib.error.URLError("dns fail")

    cache = ShortLinkResolver(clock=lambda: now["t"], opener=failing_opener)
    monkeypatch.setattr(desktop_ingest, "_SHORT_LINK_CACHE", cache)

    with pytest.raises(desktop_ingest.IngestResolveError):
        cache.resolve("https://b23.tv/abc123")
    # Within the failure TTL the cached failure must not retry the network.
    with pytest.raises(desktop_ingest.IngestResolveError):
        cache.resolve("https://b23.tv/abc123")
    assert calls["n"] == 1

    # Advance past the short failure TTL: the next call retries.
    now["t"] += 60.0
    with pytest.raises(desktop_ingest.IngestResolveError):
        cache.resolve("https://b23.tv/abc123")
    assert calls["n"] == 2


def test_short_link_failure_backoff_grows_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    now = {"t": 0.0}
    cache = ShortLinkResolver(
        clock=lambda: now["t"],
        opener=_failing_opener(),
        failure_base_ttl=15.0,
        failure_ttl_cap=300.0,
    )
    with pytest.raises(desktop_ingest.IngestResolveError):
        cache.resolve("https://b23.tv/x")
    entry = cache._cache["https://b23.tv/x"]
    first_ttl = entry.expires_at - now["t"]

    now["t"] += 20.0  # past the first short TTL
    with pytest.raises(desktop_ingest.IngestResolveError):
        cache.resolve("https://b23.tv/x")
    entry = cache._cache["https://b23.tv/x"]
    second_ttl = entry.expires_at - now["t"]
    assert second_ttl > first_ttl  # exponential backoff on consecutive failures


def test_short_link_resolution_failure_does_not_break_canonical() -> None:
    cache = ShortLinkResolver(opener=_failing_opener())
    resolved = desktop_ingest._resolve_short_link("https://b23.tv/abc123", cache=cache)
    assert resolved == "https://b23.tv/abc123"
    # No exception escapes canonical_url / source_key on a dead short link.
    assert desktop_ingest.canonical_url("https://b23.tv/abc123")
    assert desktop_ingest.source_key("https://b23.tv/abc123")


# --------------------------------------------------------------------------- #
# Canonical URL / source key
# --------------------------------------------------------------------------- #


def test_canonical_and_source_key_are_stable_across_variants() -> None:
    url = "https://www.bilibili.com/video/BV14Cetz4E43?vd_source=x&p=17&t=92"
    assert desktop_ingest.canonical_url(url) == "https://www.bilibili.com/video/BV14Cetz4E43?p=17"
    mobile = "https://m.bilibili.com/video/BV14Cetz4E43?p=17"
    assert desktop_ingest.source_key(url) == desktop_ingest.source_key(mobile)

    yt = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=foo"
    assert desktop_ingest.canonical_url(yt) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert desktop_ingest.source_key(yt) == desktop_ingest.source_key("https://youtu.be/dQw4w9WgXcQ")


def test_short_link_canonical_matches_direct_video(monkeypatch: pytest.MonkeyPatch) -> None:
    final = "https://www.bilibili.com/video/BV14Cetz4E43?p=17"
    cache = ShortLinkResolver(opener=_fake_opener(final))
    monkeypatch.setattr(desktop_ingest, "_SHORT_LINK_CACHE", cache)

    short = "https://b23.tv/abc123"
    assert desktop_ingest.canonical_url(short) == desktop_ingest.canonical_url(final)
    assert desktop_ingest.source_key(short) == desktop_ingest.source_key(final)


def test_run_matching_compat() -> None:
    url = "https://www.bilibili.com/video/BV14Cetz4E43?vd_source=x&p=17&t=92"
    run = {
        "run_id": "r1",
        "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
        "bvid": "BV14Cetz4E43",
    }
    assert desktop_ingest.run_matches_url(run, url) is True
    assert desktop_ingest.find_run_for_url([run], url) is run


# --------------------------------------------------------------------------- #
# Preferences policy
# --------------------------------------------------------------------------- #


def test_allowed_policy_ask_off_and_whitelist(monkeypatch: pytest.MonkeyPatch) -> None:
    def prefs(policy, whitelist=None):
        return {
            "auto_ingest_policy": policy,
            "auto_ingest_whitelist": whitelist or ["bilibili.com", "b23.tv", "youtube.com"],
        }

    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: prefs("off"))
    assert desktop_ingest.allowed_by_preferences(object(), "https://www.bilibili.com/video/BV14Cetz4E43")[0] is False
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: prefs("ask"))
    assert desktop_ingest.allowed_by_preferences(object(), "https://www.bilibili.com/video/BV14Cetz4E43")[0] is False
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: prefs("whitelist_auto"))
    assert desktop_ingest.allowed_by_preferences(object(), "https://www.bilibili.com/video/BV14Cetz4E43")[0] is True
    assert desktop_ingest.allowed_by_preferences(object(), "https://example.com/video/1")[0] is False


# --------------------------------------------------------------------------- #
# Mode decision / plan
# --------------------------------------------------------------------------- #


def test_decide_mode_defaults_short_video_to_quick() -> None:
    assert desktop_ingest.decide_ingest_mode("https://www.douyin.com/video/7412345678901234567") == "quick"
    assert desktop_ingest.decide_ingest_mode("https://www.xiaohongshu.com/explore/65a1b2c3d4e5f607080912345") == "quick"
    assert desktop_ingest.decide_ingest_mode("https://www.bilibili.com/video/BV14Cetz4E43") == "run"
    assert desktop_ingest.decide_ingest_mode("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "run"


def test_decide_mode_explicit_override_and_validation() -> None:
    assert desktop_ingest.decide_ingest_mode("https://www.bilibili.com/video/BV14Cetz4E43", mode="quick") == "quick"
    assert desktop_ingest.decide_ingest_mode("https://www.douyin.com/video/7412345678901234567", mode="run") == "run"
    with pytest.raises(ValueError):
        desktop_ingest.decide_ingest_mode("https://www.bilibili.com/video/BV14Cetz4E43", mode="hack")


def test_plan_ingest_carries_mode_kind_reason_and_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: {
        "auto_ingest_policy": "whitelist_auto",
        "auto_ingest_whitelist": ["douyin.com", "xiaohongshu.com"],
    })
    plan = desktop_ingest.plan_ingest(
        object(), "https://www.douyin.com/video/7412345678901234567"
    )
    assert plan["mode"] == "quick"
    assert plan["kind"] == "douyin"
    assert plan["reason"] == "video"
    assert plan["url"] == "https://www.douyin.com/video/7412345678901234567"
    assert plan["allowed"] is True


# --------------------------------------------------------------------------- #
# Submission payload
# --------------------------------------------------------------------------- #


def _patch_submission(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    captured: list[dict[str, object]] = []

    monkeypatch.setattr("classmate.launcher.ensure_api_running", lambda _s: (True, "http://127.0.0.1:9"))
    monkeypatch.setattr("classmate.api.load_api_token", lambda _s: "token")

    def fake_request(url, *, token, method="GET", payload=None, timeout=10.0):
        captured.append({"url": url, "payload": payload})
        return {"id": "job-1", "status": "queued"}

    monkeypatch.setattr(desktop_ingest, "_request_json", fake_request)
    return captured


def test_submit_short_video_uses_quick_and_idempotency_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: {
        "auto_ingest_policy": "whitelist_auto",
        "auto_ingest_whitelist": ["douyin.com"],
    })
    captured = _patch_submission(monkeypatch)

    result = desktop_ingest.submit_auto_ingest(object(), "https://www.douyin.com/video/7412345678901234567")
    assert result["mode"] == "quick"
    payload = captured[0]["payload"]
    assert payload["mode"] == "quick"
    assert payload["source"] == "https://www.douyin.com/video/7412345678901234567"
    assert payload["scenario"] == "general"
    assert payload["idempotency_key"].startswith("auto:")
    # Repeated submission reuses the same idempotency key.
    desktop_ingest.submit_auto_ingest(object(), "https://www.douyin.com/video/7412345678901234567")
    assert captured[1]["payload"]["idempotency_key"] == payload["idempotency_key"]


def test_submit_long_form_uses_run_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: {
        "auto_ingest_policy": "whitelist_auto",
        "auto_ingest_whitelist": ["bilibili.com"],
    })
    captured = _patch_submission(monkeypatch)

    result = desktop_ingest.submit_auto_ingest(object(), "https://www.bilibili.com/video/BV14Cetz4E43?p=17")
    assert result["mode"] == "run"
    assert captured[0]["payload"]["mode"] == "run"
    assert captured[0]["payload"]["source"] == "https://www.bilibili.com/video/BV14Cetz4E43?p=17"


def test_submit_explicit_mode_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: {
        "auto_ingest_policy": "whitelist_auto",
        "auto_ingest_whitelist": ["bilibili.com"],
    })
    captured = _patch_submission(monkeypatch)

    desktop_ingest.submit_auto_ingest(
        object(), "https://www.bilibili.com/video/BV14Cetz4E43", mode="quick"
    )
    assert captured[0]["payload"]["mode"] == "quick"


def test_submit_propagates_api_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: {
        "auto_ingest_policy": "whitelist_auto",
        "auto_ingest_whitelist": ["bilibili.com"],
    })
    _patch_submission(monkeypatch)

    def failing_request(url, *, token, method="GET", payload=None, timeout=10.0):
        raise RuntimeError("HTTP 500: boom")

    monkeypatch.setattr(desktop_ingest, "_request_json", failing_request)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        desktop_ingest.submit_auto_ingest(object(), "https://www.bilibili.com/video/BV14Cetz4E43")
