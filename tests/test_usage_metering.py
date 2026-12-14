"""Token metering tests.

The point of these tests is to keep the per-run cost number honest: it must come
from provider-reported usage, be summed across the text and vision clients, and
never invent a number when the provider omits usage.
"""

import httpx

from classmate.config import Settings
from classmate.llm import OpenAICompatibleClient
from classmate.orchestrator import Orchestrator


def _settings(tmp_path, **overrides):
    base = dict(
        data_dir=tmp_path,
        llm_base_url="http://text.local/v1",
        llm_api_key="text-key",
        text_model="text-model",
        vision_base_url="http://vision.local/v1",
        vision_api_key="vision-key",
        vision_model="vision-model",
        enable_vision=True,
        price_input_per_million=6.0,
        price_output_per_million=30.0,
    )
    base.update(overrides)
    return Settings(**base)


def _client(settings, usage):
    def handler(request):
        payload = {"choices": [{"message": {"content": "ok"}}]}
        if usage is not None:
            payload["usage"] = usage
        return httpx.Response(200, json=payload)

    return OpenAICompatibleClient(settings, transport=httpx.MockTransport(handler))


def test_client_accumulates_usage_across_calls(tmp_path):
    client = _client(_settings(tmp_path), {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200})
    client.chat([{"role": "user", "content": "a"}], max_tokens=8, retries=0)
    client.chat([{"role": "user", "content": "b"}], max_tokens=8, retries=0)
    assert client.usage == {"calls": 2, "prompt_tokens": 2000, "completion_tokens": 400, "total_tokens": 2400}
    client.close()


def test_missing_usage_does_not_crash_or_invent_numbers(tmp_path):
    client = _client(_settings(tmp_path), None)
    assert client.chat([{"role": "user", "content": "a"}], max_tokens=8, retries=0) == "ok"
    assert client.usage["total_tokens"] == 0
    assert client.usage["calls"] == 1
    client.close()


def test_malformed_usage_is_ignored(tmp_path):
    client = _client(_settings(tmp_path), {"prompt_tokens": "不是数字", "completion_tokens": None, "total_tokens": 5})
    client.chat([{"role": "user", "content": "a"}], max_tokens=8, retries=0)
    assert client.usage["prompt_tokens"] == 0
    assert client.usage["completion_tokens"] == 0
    assert client.usage["total_tokens"] == 5
    client.close()


def test_orchestrator_sums_text_and_vision_and_prices_it(tmp_path):
    settings = _settings(tmp_path)
    orch = Orchestrator.__new__(Orchestrator)
    orch.settings = settings
    orch.llm = _client(settings, {"prompt_tokens": 300_000, "completion_tokens": 20_000, "total_tokens": 320_000})
    orch.vision_llm = _client(settings, {"prompt_tokens": 100_000, "completion_tokens": 10_000, "total_tokens": 110_000})
    orch.llm.chat([{"role": "user", "content": "a"}], max_tokens=8, retries=0)
    orch.vision_llm.chat([{"role": "user", "content": "b"}], max_tokens=8, retries=0)

    usage = orch._token_usage()
    assert usage["prompt_tokens"] == 400_000
    assert usage["completion_tokens"] == 30_000
    assert usage["total_tokens"] == 430_000
    # 0.4M * 6 + 0.03M * 30 = 2.4 + 0.9 = 3.3
    assert usage["estimated_cost_cny"] == 3.3
    assert usage["price_per_million"] == {"input": 6.0, "output": 30.0}
    orch.llm.close()
    orch.vision_llm.close()


def test_orchestrator_handles_absent_vision_client(tmp_path):
    settings = _settings(tmp_path, enable_vision=False, vision_model="")
    orch = Orchestrator.__new__(Orchestrator)
    orch.settings = settings
    orch.llm = _client(settings, {"prompt_tokens": 1_000, "completion_tokens": 100, "total_tokens": 1_100})
    orch.vision_llm = None
    orch.llm.chat([{"role": "user", "content": "a"}], max_tokens=8, retries=0)
    usage = orch._token_usage()
    assert usage["total_tokens"] == 1_100
    assert usage["estimated_cost_cny"] == 0.009
    orch.llm.close()
