from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Iterable

import httpx

from .config import Settings
from .http_utils import make_client as _make_client
from .utils import extract_json_object, truncate_text


class LLMError(RuntimeError):
    pass


class OpenAICompatibleClient:
    """Small OpenAI-compatible client with explicit failure and no secret logging.

    A client can be pointed at a different endpoint than the text model (for example
    when text runs on a local bridge and vision runs on a cloud provider).
    """

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
    ):
        self.settings = settings
        self.base_url = (settings.llm_base_url if base_url is None else base_url).rstrip("/")
        self.api_key = settings.llm_api_key if api_key is None else api_key
        self._client = _make_client(timeout=settings.request_timeout, transport=transport)
        # Running totals from provider-reported usage; the release report turns these
        # into a per-run cost estimate so "how much does one lecture cost" is measured
        # instead of guessed.
        self.usage: dict[str, int] = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        # Per-call latency makes p17-style "same tokens, 95s vs 122s" visible
        # instead of attributing it to ASR or the runner. Bounded so a long
        # session cannot grow the report without limit.
        self.timings: list[dict[str, Any]] = []
        # Multiple request threads share a pooled client and update usage/timings.
        self._usage_lock = threading.Lock()

    def _record_usage(self, usage: Any, *, seconds: float | None = None) -> None:
        # Counted for every successful response, even when the provider omits usage,
        # so a run can still report how many calls it actually made.
        with self._usage_lock:
            self._record_usage_locked(usage, seconds=seconds)

    def _record_usage_locked(self, usage: Any, *, seconds: float | None = None) -> None:
        self.usage["calls"] += 1
        if seconds is not None:
            def _as_int(value: Any) -> int:
                try:
                    return int(value or 0)
                except (TypeError, ValueError):
                    return 0

            self.timings.append(
                {
                    "model": str(self.settings.text_model or ""),
                    "seconds": round(float(seconds), 3),
                    "prompt_tokens": _as_int(usage.get("prompt_tokens")) if isinstance(usage, dict) else 0,
                    "completion_tokens": _as_int(usage.get("completion_tokens")) if isinstance(usage, dict) else 0,
                }
            )
            del self.timings[:-40]
        if not isinstance(usage, dict):
            return
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            try:
                self.usage[key] += int(usage.get(key) or 0)
            except (TypeError, ValueError):
                pass

    @classmethod
    def for_vision(cls, settings: Settings, transport: httpx.BaseTransport | None = None) -> "OpenAICompatibleClient":
        return cls(settings, transport, base_url=settings.vision_base, api_key=settings.vision_key)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "OpenAICompatibleClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        # Ark serves /api/v3/chat/completions; appending /v1 to it yields a 404 with
        # an empty body, which looks like a model problem but is a path problem.
        if re.search(r"/v\d+[a-z0-9]*$", base):
            return base + "/chat/completions"
        return base + "/v1/chat/completions"

    def available(self) -> bool:
        return bool(self.base_url and self.api_key)

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        timeout: float | None = None,
        retries: int = 3,
    ) -> str:
        if not self.available():
            raise LLMError("LLM 未配置：请设置 CLASSMATE_LLM_BASE_URL 与 CLASSMATE_LLM_API_KEY（视觉模型可另配 CLASSMATE_VISION_BASE_URL / CLASSMATE_VISION_API_KEY）")
        payload: dict[str, Any] = {
            "model": model or self.settings.text_model or "auto",
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if self.settings.disable_thinking:
            # Measured on this account: thinking on = 121s to first token, 135s total.
            # thinking off = 2.4s to first token, 30s total, same output length.
            # Writing a note out of a transcript is transcription of structure, not
            # a reasoning problem, so the wait bought nothing.
            payload["thinking"] = {"type": "disabled"}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            started = time.monotonic()
            try:
                response = self._client.post(
                    self._endpoint(),
                    headers=headers,
                    json=payload,
                    timeout=timeout or self.settings.request_timeout,
                )
                if response.status_code == 429:
                    last_error = LLMError(f"LLM HTTP 429: {response.text[:500]}")
                    if attempt < retries:
                        # The gateway may ask for 12s while the client used to
                        # retry after 0.8s. Sleep the advertised interval instead
                        # of burning every attempt inside the same rate window.
                        time.sleep(_retry_after_seconds(response))
                        continue
                    break
                if response.status_code in {408, 409, 425} or response.status_code >= 500:
                    raise LLMError(f"LLM HTTP {response.status_code}: {response.text[:500]}")
                if response.status_code >= 400:
                    raise LLMError(f"LLM HTTP {response.status_code}: {response.text[:500]}")
                data = response.json()
                self._record_usage(
                    data.get("usage") if isinstance(data, dict) else None,
                    seconds=time.monotonic() - started,
                )
                return _response_text(data)
            except (httpx.HTTPError, ValueError, LLMError) as exc:
                # Some endpoints reject unknown fields instead of ignoring them.
                # Drop the hint and retry rather than failing the whole run.
                if "thinking" in payload and "thinking" in str(exc).lower():
                    payload.pop("thinking", None)
                    continue
                last_error = exc
                if attempt < retries:
                    time.sleep(0.8 * (2**attempt))
                    continue
                break
        raise LLMError(str(last_error) if last_error else "LLM 请求失败")

    def json_chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        text = self.chat(messages, **kwargs)
        try:
            return extract_json_object(text)
        except ValueError as exc:
            raise LLMError(f"模型没有返回可解析 JSON：{truncate_text(text, 700)}") from exc

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        timeout: float | None = None,
        retries: int = 0,
    ):
        """Yield provider delta text as it arrives (OpenAI-compatible SSE).

        Retries only happen before the first delta is yielded; once the caller
        has seen partial text we cannot transparently replay without duplicating
        it, so a mid-stream error is raised as ``LLMError`` for the caller to
        replace with its fallback.
        """
        if not self.available():
            raise LLMError("LLM 未配置：请设置 CLASSMATE_LLM_BASE_URL 与 CLASSMATE_LLM_API_KEY（视觉模型可另配 CLASSMATE_VISION_BASE_URL / CLASSMATE_VISION_API_KEY）")
        payload: dict[str, Any] = {
            "model": model or self.settings.text_model or "auto",
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
        if self.settings.disable_thinking:
            payload["thinking"] = {"type": "disabled"}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            started = time.monotonic()
            yielded = False
            try:
                with self._client.stream(
                    "POST",
                    self._endpoint(),
                    headers=headers,
                    json=payload,
                    timeout=timeout or self.settings.request_timeout,
                ) as response:
                    if response.status_code >= 400:
                        response.read()
                        body = response.text[:500]
                        if response.status_code == 429:
                            last_error = LLMError(f"LLM HTTP 429: {body}")
                            if attempt < retries:
                                time.sleep(_retry_after_seconds(response))
                                continue
                            break
                        raise LLMError(f"LLM HTTP {response.status_code}: {body}")
                    usage: Any = None
                    for raw_line in response.iter_lines():
                        line = raw_line.strip() if isinstance(raw_line, str) else str(raw_line).strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if not data:
                            continue
                        if data == "[DONE]":
                            break
                        try:
                            obj = json.loads(data)
                        except ValueError:
                            continue
                        if isinstance(obj, dict) and obj.get("usage"):
                            usage = obj.get("usage")
                        choices = obj.get("choices") if isinstance(obj, dict) else None
                        if not choices:
                            continue
                        delta = choices[0].get("delta") if isinstance(choices[0], dict) else None
                        piece = delta.get("content") if isinstance(delta, dict) else None
                        if isinstance(piece, str) and piece:
                            yielded = True
                            yield piece
                    self._record_usage(usage, seconds=time.monotonic() - started)
                    return
            except (httpx.HTTPError, ValueError, LLMError) as exc:
                if "thinking" in payload and "thinking" in str(exc).lower():
                    payload.pop("thinking", None)
                    if not yielded:
                        continue
                last_error = exc
                if yielded:
                    raise LLMError(str(exc)) from exc
                if attempt < retries:
                    time.sleep(0.8 * (2**attempt))
                    continue
                break
        raise LLMError(str(last_error) if last_error else "LLM 流式请求失败")


# -- shared pooled client ----------------------------------------------------
#
# Each ``OpenAICompatibleClient`` owns an httpx connection pool. Rebuilding one
# per submission pays a fresh TLS handshake every time, which is the bulk of the
# per-practice-request latency. The registry keeps one pooled client alive per
# settings fingerprint and rebuilds (closing the old pool) when the endpoint,
# key, model or timeout changes.

_shared_lock = threading.RLock()
_shared_text_clients: dict[str, "OpenAICompatibleClient"] = {}
# Backward-compatible alias for older scripts/tests that inspected the text pool.
_shared_clients = _shared_text_clients
_shared_vision_clients: dict[str, "OpenAICompatibleClient"] = {}
# Clients evicted after a settings change may still serve in-flight requests;
# close them only after a grace period longer than one request timeout.
_retired_clients: list["OpenAICompatibleClient"] = []
_RETIRED_CLOSE_DELAY_S = 150.0


def _retire_client(client: "OpenAICompatibleClient") -> None:
    with _shared_lock:
        _retired_clients.append(client)

    def _close() -> None:
        with _shared_lock:
            if client not in _retired_clients:
                return
            _retired_clients.remove(client)
        try:
            client.close()
        except Exception:
            pass

    timer = threading.Timer(_RETIRED_CLOSE_DELAY_S, _close)
    timer.daemon = True
    timer.start()


def _safe_close_client(client: "OpenAICompatibleClient") -> None:
    try:
        client.close()
    except Exception:
        pass


def _settings_fingerprint(settings: Settings) -> str:
    return "|".join(
        str(getattr(settings, attr, ""))
        for attr in ("llm_base_url", "llm_api_key", "text_model", "request_timeout", "disable_thinking")
    )


def _vision_fingerprint(settings: Settings) -> str:
    return "|".join(
        str(getattr(settings, attr, ""))
        for attr in ("vision_base_url", "vision_api_key", "vision_model", "llm_base_url", "llm_api_key", "request_timeout")
    )


def _shared_client_for(
    registry: dict[str, "OpenAICompatibleClient"],
    key: str,
    factory,
) -> "OpenAICompatibleClient":
    with _shared_lock:
        client = registry.get(key)
        if client is None:
            # Evict only stale entries in the same pool: closing a text client
            # while a vision request is in flight (or vice versa) would kill the
            # other call with a closed-transport error.
            for old_key, old in list(registry.items()):
                if old_key != key:
                    # Defer close so requests still using the previous pooled
                    # client can finish instead of failing on a closed transport.
                    _retire_client(old)
            registry.clear()
            client = factory()
            registry[key] = client
        return client


def get_shared_client(settings: Settings) -> "OpenAICompatibleClient":
    """Return the pooled text client matching the current settings, building it once."""
    return _shared_client_for(
        _shared_text_clients,
        _settings_fingerprint(settings),
        lambda: OpenAICompatibleClient(settings),
    )


def get_shared_vision_client(settings: Settings) -> "OpenAICompatibleClient":
    """Return the pooled vision client; separate pool from the text client."""
    if not bool(getattr(settings, "vision_configured", False)):
        raise LLMError(
            "视觉模型还没配置好：请在 .env 启用 CLASSMATE_ENABLE_VISION=true 并填写 CLASSMATE_VISION_MODEL"
            "（留空 VISION_BASE_URL / VISION_API_KEY 会复用文本接口）。"
        )
    return _shared_client_for(
        _shared_vision_clients,
        _vision_fingerprint(settings),
        lambda: OpenAICompatibleClient.for_vision(settings),
    )


def close_shared_clients() -> None:
    """Close every pooled client and drop the registry. Shutdown/test hook."""
    with _shared_lock:
        for registry in (_shared_text_clients, _shared_vision_clients):
            for client in registry.values():
                _safe_close_client(client)
            registry.clear()
        retired, _retired_clients[:] = list(_retired_clients), []
        for client in retired:
            _safe_close_client(client)


def _retry_after_seconds(response: httpx.Response, default: float = 12.0) -> float:
    """Return a bounded server-advertised retry delay for 429 responses."""
    raw = (response.headers.get("retry-after") or "").strip()
    if raw:
        try:
            delay = float(raw)
        except ValueError:
            delay = default
    else:
        match = re.search(r"retry after\s+(\d+(?:\.\d+)?)", response.text or "", re.IGNORECASE)
        delay = float(match.group(1)) if match else default
    return max(1.0, min(60.0, delay))


def _response_text(data: dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        raise LLMError(f"LLM 响应缺少 choices：{truncate_text(json.dumps(data, ensure_ascii=False), 700)}")
    message = choices[0].get("message") or {}
    content = message.get("content", "")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") in {"text", "output_text"}:
                parts.append(str(item.get("text", "")))
        content = "".join(parts)
    content = (content or "").strip()
    if not content:
        reasoning = (message.get("reasoning_content") or "").strip()
        if reasoning:
            raise LLMError(f"模型只返回了 reasoning_content，没有最终回答。请提高 max_tokens。reasoning 片段：{truncate_text(reasoning, 500)}")
        raise LLMError("模型返回了空文本")
    return content


def image_data_url(path: str, mime: str | None = None) -> str:
    import base64
    from pathlib import Path

    suffix = Path(path).suffix.lower()
    if mime is None:
        mime = "image/png" if suffix == ".png" else "image/jpeg"
    data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


def vision_user_message(text: str, image_paths: Iterable[str]) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for path in image_paths:
        content.append({"type": "image_url", "image_url": {"url": image_data_url(path)}})
    return {"role": "user", "content": content}


def vision_message_with_images(text: str, images: Iterable[tuple[str, str]]) -> dict[str, Any]:
    """Multimodal user message where every image carries a label the model can cite.

    images: (local_path, label) pairs. Labels are plain text parts placed right before
    each image so the model can map a description back to a markdown path.
    """
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for path, label in images:
        if label:
            content.append({"type": "text", "text": label})
        content.append({"type": "image_url", "image_url": {"url": image_data_url(path), "detail": "high"}})
    return {"role": "user", "content": content}
