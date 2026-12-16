"""Small httpx helpers shared by the desktop/API/LLM clients."""

from __future__ import annotations

from typing import Any

import httpx


def make_client(*, local: bool = False, **kwargs: Any) -> httpx.Client:
    """Build an ``httpx.Client`` without dying on a malformed proxy env.

    Local clients (profile/API on 127.0.0.1) must never route through a system
    proxy, so they opt out of env proxies entirely. Remote LLM clients keep
    proxy support when the environment is valid, and fall back to a direct
    client if ``NO_PROXY``/``HTTP_PROXY`` contains an entry httpx cannot parse
    (Windows shells sometimes expose IPv6 ranges such as ``::1``).
    """
    if local:
        kwargs["trust_env"] = False
        return httpx.Client(**kwargs)
    try:
        return httpx.Client(**kwargs)
    except (httpx.InvalidURL, ValueError):
        kwargs["trust_env"] = False
        kwargs.pop("mounts", None)
        return httpx.Client(**kwargs)