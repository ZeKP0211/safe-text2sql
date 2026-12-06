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


def test_openai_adapter_thinking_controls_and_effort_mapping() -> None:
    # 1. Default (unset): sends neither reasoning_effort nor extra_body
    fake_default = _FakeOpenAIClient([_make_fake_response("SELECT 1;")])
    adapter_default = OpenAILLMAdapter(model="gpt-4o-mini", client=fake_default)
    adapter_default.generate("sys", "q")
    call_default = fake_default.completions.calls[0]
    assert "reasoning_effort" not in call_default
    assert "extra_body" not in call_default

    # 2. DeepSeek thinking enabled + effort=high + strips inline <think> tags
    fake_ds = _FakeOpenAIClient(
        [_make_fake_response("<think>分析表结构...</think>\nSELECT id FROM orders;")]
    )
    adapter_ds = OpenAILLMAdapter(
        model="deepseek-chat",
        base_url="https://api.deepseek.com",
        enable_thinking=True,
        thinking_effort="high",
        client=fake_ds,
    )
    resp_ds = adapter_ds.generate("sys", "q")
    assert resp_ds.content == "SELECT id FROM orders;"
    call_ds = fake_ds.completions.calls[0]
    assert call_ds["reasoning_effort"] == "high"
    assert call_ds["extra_body"] == {"thinking": {"type": "enabled"}}

    # 3. DeepSeek thinking explicitly disabled overrides thinking_effort
    fake_ds_off = _FakeOpenAIClient([_make_fake_response("SELECT 1;")])
    adapter_ds_off = OpenAILLMAdapter(
        model="deepseek-chat",
        base_url="https://api.deepseek.com",
        enable_thinking=False,
        thinking_effort="high",
        client=fake_ds_off,
    )
    adapter_ds_off.generate("sys", "q")
    call_ds_off = fake_ds_off.completions.calls[0]
    assert "reasoning_effort" not in call_ds_off
    assert call_ds_off["extra_body"] == {"thinking": {"type": "disabled"}}

    # 4. Official OpenAI with enable_thinking=True defaults reasoning_effort to medium
    fake_oai = _FakeOpenAIClient([_make_fake_response("SELECT 1;")])
    adapter_oai = OpenAILLMAdapter(
        model="o3-mini",
        base_url="https://api.openai.com/v1",
        enable_thinking=True,
        client=fake_oai,
    )
    adapter_oai.generate("sys", "q")
    call_oai = fake_oai.completions.calls[0]
    assert call_oai["reasoning_effort"] == "medium"
    assert "extra_body" not in call_oai

    # 5. Generic OpenAI-compatible (e.g. DashScope/Qwen) + per-call override
    fake_qwen = _FakeOpenAIClient([_make_fake_response("SELECT 1;")])
    adapter_qwen = OpenAILLMAdapter(
        model="qwen-plus",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        enable_thinking=False,
        client=fake_qwen,
    )
    adapter_qwen.generate("sys", "q", enable_thinking=True, thinking_effort="low")
    call_qwen = fake_qwen.completions.calls[0]
    assert call_qwen["reasoning_effort"] == "low"
    assert call_qwen["extra_body"] == {"enable_thinking": True}

    # 6. Invalid thinking_effort raises ValueError
    with pytest.raises(ValueError, match="Unsupported thinking_effort"):
        OpenAILLMAdapter(model="gpt-4o-mini", thinking_effort="ultra")


def test_openai_adapter_reads_thinking_settings_from_env_and_reports_actual_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_ENABLE_THINKING", "true")
    monkeypatch.setenv("LLM_THINKING_EFFORT", "low")

    fake_err = _FakeOpenAIClient([TypeError("boom")])
    adapter = OpenAILLMAdapter(
        model="deepseek-chat",
        base_url="https://api.deepseek.com",
        max_network_retries=2,
        client=fake_err,
    )
    assert adapter.enable_thinking is True
    assert adapter.thinking_effort == "low"

    with pytest.raises(AdapterError) as exc_info:
        adapter.generate("sys", "q")
    # Non-retryable TypeError stopped on attempt 1, so attempts must report 1 (not 3).
    assert exc_info.value.error.details["attempts"] == 1
