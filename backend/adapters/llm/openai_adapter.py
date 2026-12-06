"""OpenAI-compatible LLM adapter implementing BaseLLMAdapter (B11).

Supports OpenAI and any OpenAI-compatible endpoint (DeepSeek, DashScope, vLLM, etc.):
- API key, base URL, and model name loaded from parameters or environment variables
  (`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `LLM_MODEL`); never hardcodes secrets.
- Enforces call timeout and bounded network retries on transient network/rate-limit errors
  (network retries stay internal to the adapter and are NOT counted as SQL repair attempts).
- Extracts normalized TokenUsage and latency_ms into `LLMResponse`.
- Converts provider/network failures into sanitized `AdapterError(ErrorCode.LLM_ERROR)`.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Optional

from backend.contracts import (
    AdapterError,
    BaseLLMAdapter,
    ErrorCode,
    LLMResponse,
    StageName,
    StructuredError,
    TokenUsage,
)


def _is_retryable_exception(exc: Exception) -> bool:
    """Identify transient network/rate-limit/5xx failures eligible for bounded network retry."""
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    name = type(exc).__name__
    if name in {
        "APITimeoutError",
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
    }:
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and (status_code == 429 or 500 <= status_code < 600):
        return True
    return False


class OpenAILLMAdapter(BaseLLMAdapter):
    """OpenAI-compatible chat completions adapter with bounded network retries and usage tracking."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        provider: str = "openai",
        max_network_retries: int = 2,
        retry_backoff_seconds: float = 0.5,
        default_timeout_seconds: float = 30.0,
        client: Optional[Any] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "").strip()
        raw_base_url = (
            base_url if base_url is not None else os.getenv("OPENAI_BASE_URL", "").strip()
        )
        self._base_url = raw_base_url or None
        self._model = (
            model if model is not None else os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
        ) or "gpt-4o-mini"
        self._provider = provider.strip() or "openai"
        self._max_network_retries = max(0, min(int(max_network_retries), 5))
        self._retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self._default_timeout_seconds = max(1.0, float(default_timeout_seconds))
        self._client = client
        self._sleep_fn = sleep_fn

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return self._model

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client

        if not self._api_key:
            raise AdapterError(
                StructuredError(
                    code=ErrorCode.LLM_ERROR,
                    message="未配置 LLM API Key（请设置环境变量 OPENAI_API_KEY）。",
                    stage=StageName.SQL_GENERATOR.value,
                    details={"provider": self._provider},
                )
            )

        try:
            from openai import OpenAI
        except ImportError as exc:
            raise AdapterError(
                StructuredError(
                    code=ErrorCode.LLM_ERROR,
                    message="未安装 openai Python SDK，请先安装 backend/requirements.txt。",
                    stage=StageName.SQL_GENERATOR.value,
                    details={"provider": self._provider},
                )
            ) from exc

        # Disable SDK-internal retries so bounded retry policy is controlled explicitly here.
        kwargs: dict[str, Any] = {
            "api_key": self._api_key,
            "max_retries": 0,
            "timeout": self._default_timeout_seconds,
        }
        if self._base_url:
            kwargs["base_url"] = self._base_url
        self._client = OpenAI(**kwargs)
        return self._client

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LLMResponse:
        client = self._get_client()
        effective_timeout = max(0.1, float(timeout_seconds or self._default_timeout_seconds))
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        last_exc: Optional[Exception] = None
        total_attempts = 1 + self._max_network_retries
        start_perf = time.perf_counter()

        for attempt_idx in range(total_attempts):
            try:
                raw_response = client.chat.completions.create(
                    model=self._model,
                    messages=messages,
                    temperature=temperature,
                    timeout=effective_timeout,
                )
                latency_ms = round((time.perf_counter() - start_perf) * 1000.0, 3)
                content = self._extract_content(raw_response)
                usage = self._extract_usage(raw_response)
                resolved_model = str(getattr(raw_response, "model", None) or self._model)
                return LLMResponse(
                    content=content,
                    model=resolved_model,
                    provider=self._provider,
                    latency_ms=latency_ms,
                    usage=usage,
                )
            except AdapterError:
                raise
            except Exception as exc:
                last_exc = exc
                is_last = attempt_idx >= total_attempts - 1
                if is_last or not _is_retryable_exception(exc):
                    break
                if self._retry_backoff_seconds > 0:
                    self._sleep_fn(self._retry_backoff_seconds * (2**attempt_idx))

        raise self._translate_error(last_exc, attempts=total_attempts)

    @staticmethod
    def _extract_content(raw_response: Any) -> str:
        choices = getattr(raw_response, "choices", None)
        if not choices:
            return ""
        first = choices[0]
        message = getattr(first, "message", None)
        if message is None:
            return ""
        content = getattr(message, "content", None)
        return str(content) if content is not None else ""

    @staticmethod
    def _extract_usage(raw_response: Any) -> TokenUsage:
        usage = getattr(raw_response, "usage", None)
        if usage is None:
            return TokenUsage()
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(
            getattr(usage, "total_tokens", 0) or (prompt_tokens + completion_tokens)
        )
        return TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )

    def _translate_error(
        self, exc: Optional[Exception], *, attempts: int
    ) -> AdapterError:
        exc_type = type(exc).__name__ if exc is not None else "UnknownError"
        status_code = getattr(exc, "status_code", None) if exc is not None else None

        if exc_type == "AuthenticationError" or status_code == 401:
            msg = "LLM 服务认证失败，请检查 API Key 配置。"
        elif exc_type == "RateLimitError" or status_code == 429:
            msg = "LLM 服务触发限流，已达到最大网络重试次数。"
        elif exc_type in {"APITimeoutError", "TimeoutError"}:
            msg = "LLM 服务调用超时，请稍后重试。"
        elif exc_type in {"APIConnectionError", "ConnectionError"}:
            msg = "无法连接到 LLM 服务端点，请检查网络或 BASE_URL 配置。"
        else:
            msg = f"LLM 服务调用失败（{exc_type}）。"

        details: dict[str, Any] = {
            "provider": self._provider,
            "model": self._model,
            "error_type": exc_type,
            "attempts": attempts,
        }
        if status_code is not None:
            details["status_code"] = status_code

        return AdapterError(
            StructuredError(
                code=ErrorCode.LLM_ERROR,
                message=msg,
                stage=StageName.SQL_GENERATOR.value,
                details=details,
            )
        )
