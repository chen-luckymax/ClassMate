"""Endpoint path tests.

Ark exposes /api/v3/chat/completions. The client used to append /v1 to any base
that did not already end with /v1, producing /api/v3/v1/chat/completions and a
404 with an empty body - which reads like "model not found" but is a path bug.
"""

import httpx
import pytest

from classmate.config import Settings
from classmate.llm import OpenAICompatibleClient


def _settings(tmp_path, **overrides):
    base = dict(
        data_dir=tmp_path,
        llm_base_url="https://ark.cn-beijing.volces.com/api/v3",
        llm_api_key="key",
        text_model="model",
        vision_base_url="",
        vision_api_key="",
        vision_model="model",
        enable_vision=True,
    )
    base.update(overrides)
    return Settings(**base)


@pytest.mark.parametrize(
    "base_url,expected",
    [
        ("https://ark.cn-beijing.volces.com/api/v3", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
        ("https://ark.cn-beijing.volces.com/api/v3/", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
        ("https://api.openai.com/v1", "https://api.openai.com/v1/chat/completions"),
        ("https://api.deepseek.com", "https://api.deepseek.com/v1/chat/completions"),
        ("http://127.0.0.1:8788/v1", "http://127.0.0.1:8788/v1/chat/completions"),
        ("https://ark.cn-beijing.volces.com/api/v3/", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
    ],
)
def test_endpoint_paths(tmp_path, base_url, expected):
    client = OpenAICompatibleClient(_settings(tmp_path, llm_base_url=base_url))
    assert client._endpoint() == expected
    client.close()


def test_v3_base_sends_request_to_v3_path(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = OpenAICompatibleClient(_settings(tmp_path), transport=httpx.MockTransport(handler))
    assert client.chat([{"role": "user", "content": "hi"}], max_tokens=8, retries=0) == "ok"
    assert seen["url"].endswith("/api/v3/chat/completions")
    assert "/v3/v1/" not in seen["url"]
    client.close()


def test_429_honors_retry_after(tmp_path, monkeypatch):
    calls = 0
    delays = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                429,
                headers={"retry-after": "7"},
                json={"error": {"message": "user RPM rate limit exceeded; retry after 12 seconds"}},
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr("classmate.llm.time.sleep", lambda seconds: delays.append(seconds))
    client = OpenAICompatibleClient(_settings(tmp_path), transport=httpx.MockTransport(handler))
    assert client.chat([{"role": "user", "content": "hi"}], max_tokens=8, retries=1) == "ok"
    assert calls == 2
    assert delays == [7.0]
    client.close()


def test_vision_client_uses_vision_base_path(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    settings = _settings(
        tmp_path,
        vision_base_url="https://ark.cn-beijing.volces.com/api/v3",
        vision_api_key="vision-key",
    )
    client = OpenAICompatibleClient.for_vision(settings, transport=httpx.MockTransport(handler))
    client.chat([{"role": "user", "content": "hi"}], max_tokens=8, retries=0)
    assert seen["url"] == "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    client.close()
