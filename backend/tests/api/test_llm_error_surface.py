"""C 后端扩展：LLM 错误的可诊断性（403 语义、attempts 计数、/health 暴露的生效端点）。

背景：真实模式下 403 曾被笼统显示为「LLM 服务调用失败（PermissionDeniedError）」，
`attempts` 字段还会把「总共允许尝试次数」当成「实际尝试次数」打印出来（403 本就不重试，
实际只调了 1 次却显示 3 次），排错时极具误导性。这组用例锁住修正后的行为。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.adapters.llm import OpenAILLMAdapter
from backend.api.main import create_app
from backend.config import AppSettings
from backend.contracts import AdapterError, ErrorCode, StageName

_ENDPOINT = "https://api.deepseek.com"


class _PermissionDeniedError(Exception):
    """Mimics openai.PermissionDeniedError surface (name + status_code)."""

    status_code = 403

    def __init__(self, message: str = "permission denied") -> None:
        super().__init__(message)


_PermissionDeniedError.__name__ = "PermissionDeniedError"


class _FakeCompletions:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        raise self._exc


class _FakeClient:
    def __init__(self, exc: Exception) -> None:
        self.completions = _FakeCompletions(exc)
        self.chat = self


def _adapter(exc: Exception, *, retries: int = 3) -> tuple[OpenAILLMAdapter, _FakeClient]:
    client = _FakeClient(exc)
    adapter = OpenAILLMAdapter(
        api_key="sk-fake",
        base_url=_ENDPOINT,
        model="deepseek-chat",
        max_network_retries=retries,
        retry_backoff_seconds=0.0,
        client=client,
    )
    return adapter, client


def test_403_maps_to_actionable_message_without_retrying() -> None:
    adapter, client = _adapter(_PermissionDeniedError())

    with pytest.raises(AdapterError) as exc_info:
        adapter.generate("sys", "q")

    error = exc_info.value.error
    assert error.code is ErrorCode.LLM_ERROR
    assert error.stage == StageName.SQL_GENERATOR.value
    # 401/403 属于配置错误，重试没有意义：只应调用一次
    assert len(client.completions.calls) == 1
    assert error.details["attempts"] == 1, "attempts 必须是实际尝试次数，不是允许上限"
    assert error.details["status_code"] == 403
    assert error.details["endpoint"] == "api.deepseek.com"
    assert "403" in error.message
    assert "OPENAI_BASE_URL" in error.message


def test_retryable_error_reports_actual_attempt_count() -> None:
    adapter, client = _adapter(TimeoutError("boom"), retries=2)

    with pytest.raises(AdapterError) as exc_info:
        adapter.generate("sys", "q")

    assert len(client.completions.calls) == 3
    assert exc_info.value.error.details["attempts"] == 3


def test_health_exposes_effective_llm_endpoint_and_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", _ENDPOINT)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    settings = AppSettings(
        use_mock_pipeline=False,
        db_provider="sqlite",
        llm_provider="openai",
        llm_model="deepseek-chat",
    )
    client = TestClient(create_app(settings=settings))

    health = client.get("/health").json()

    assert health["llm_model"] == "deepseek-chat"
    assert health["llm_endpoint"] == "api.deepseek.com"
    assert health["llm_key_configured"] is True
