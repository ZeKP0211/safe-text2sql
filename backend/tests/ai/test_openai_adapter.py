"""Unit tests for OpenAILLMAdapter with injected mock client (B11 — zero API credits)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.adapters.llm import OpenAILLMAdapter
from backend.contracts import AdapterError, BaseLLMAdapter, ErrorCode


class _FakeCompletionsAPI:
    def __init__(self, behaviors: list[Any]) -> None:
        self._behaviors = list(behaviors)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        action = self._behaviors.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


class _FakeOpenAIClient:
    def __init__(self, behaviors: list[Any]) -> None:
        self.completions = _FakeCompletionsAPI(behaviors)
        self.chat = SimpleNamespace(completions=self.completions)


def _make_fake_response(content: str, prompt_tokens: int = 120, completion_tokens: int = 35) -> Any:
    return SimpleNamespace(
        model="gpt-4o-mini",
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


def test_openai_adapter_returns_structured_response_and_usage() -> None:
    fake_client = _FakeOpenAIClient([_make_fake_response("SELECT id, name FROM categories;")])
    adapter = OpenAILLMAdapter(
        model="gpt-4o-mini",
        provider="openai",
        client=fake_client,
    )
    assert isinstance(adapter, BaseLLMAdapter)
    assert adapter.provider_name == "openai"
    assert adapter.model_name == "gpt-4o-mini"

    resp = adapter.generate("system instructions", "list categories", temperature=0.0, timeout_seconds=15.0)
    assert resp.content == "SELECT id, name FROM categories;"
    assert resp.model == "gpt-4o-mini"
    assert resp.provider == "openai"
    assert resp.latency_ms >= 0.0
    assert resp.usage.prompt_tokens == 120
    assert resp.usage.completion_tokens == 35
    assert resp.usage.total_tokens == 155
    assert len(fake_client.completions.calls) == 1
    assert fake_client.completions.calls[0]["timeout"] == 15.0


def test_openai_adapter_retries_transient_network_errors_within_bound() -> None:
    sleep_calls: list[float] = []
    fake_client = _FakeOpenAIClient(
        [
            TimeoutError("temporary timeout"),
            ConnectionError("temporary reset"),
            _make_fake_response("SELECT COUNT(*) FROM orders;"),
        ]
    )
    adapter = OpenAILLMAdapter(
        max_network_retries=2,
        retry_backoff_seconds=0.1,
        client=fake_client,
        sleep_fn=sleep_calls.append,
    )

    resp = adapter.generate("sys", "count orders")
    assert resp.content == "SELECT COUNT(*) FROM orders;"
    assert len(fake_client.completions.calls) == 3
    assert sleep_calls == [0.1, 0.2]


def test_openai_adapter_stops_at_retry_limit_and_does_not_retry_auth_error() -> None:
    # 1. Exhausts bounded network retries -> AdapterError(LLM_ERROR)
    fake_timeout = _FakeOpenAIClient([TimeoutError("t1"), TimeoutError("t2")])
    adapter_retry = OpenAILLMAdapter(
        max_network_retries=1,
        retry_backoff_seconds=0.0,
        client=fake_timeout,
    )
    with pytest.raises(AdapterError) as exc_timeout:
        adapter_retry.generate("sys", "q")
    assert exc_timeout.value.error.code == ErrorCode.LLM_ERROR
    assert len(fake_timeout.completions.calls) == 2

    # 2. Non-retryable 401 AuthenticationError fails immediately on attempt 1
    class AuthenticationError(Exception):
        status_code = 401

    fake_auth = _FakeOpenAIClient([AuthenticationError("secret sk-12345 invalid")])
    adapter_auth = OpenAILLMAdapter(
        api_key="sk-should-not-leak",
        max_network_retries=3,
        retry_backoff_seconds=0.0,
        client=fake_auth,
    )
    with pytest.raises(AdapterError) as exc_auth:
        adapter_auth.generate("sys", "q")
    assert exc_auth.value.error.code == ErrorCode.LLM_ERROR
    assert len(fake_auth.completions.calls) == 1
    assert "sk-should-not-leak" not in exc_auth.value.error.message
    assert "sk-12345" not in exc_auth.value.error.message


def test_openai_adapter_missing_api_key_raises_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    adapter = OpenAILLMAdapter(api_key="", model="gpt-4o-mini")
    with pytest.raises(AdapterError) as exc_info:
        adapter.generate("sys", "q")
    assert exc_info.value.error.code == ErrorCode.LLM_ERROR
