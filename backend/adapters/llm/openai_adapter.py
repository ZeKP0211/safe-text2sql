"""OpenAI-compatible LLM adapter implementing BaseLLMAdapter (B11).

Supports OpenAI and any OpenAI-compatible endpoint (DeepSeek, DashScope/Qwen, vLLM, etc.):
- API key, base URL, model name, and thinking controls loaded from parameters or environment
  variables (`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `LLM_MODEL`, `LLM_ENABLE_THINKING`,
  `LLM_THINKING_EFFORT`); never hardcodes secrets.
- Supports toggling thinking mode (`enable_thinking`) and setting thinking intensity
  (`thinking_effort`: `minimal` | `low` | `medium` | `high`), translating cleanly across
  OpenAI (`reasoning_effort`), DeepSeek (`extra_body.thinking`), and OpenAI-compatible
  providers (`extra_body.enable_thinking`), while stripping inline `<think>...</think>` blocks.
- Enforces call timeout and bounded network retries on transient network/rate-limit errors
  (network retries stay internal to the adapter and are NOT counted as SQL repair attempts).
- Extracts normalized TokenUsage and latency_ms into `LLMResponse`.
- Converts provider/network failures into sanitized `AdapterError(ErrorCode.LLM_ERROR)`.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from backend.contracts import (
    AdapterError,
    BaseLLMAdapter,
    ErrorCode,
    LLMResponse,
    StageName,
    StructuredError,
    TokenUsage,
)

VALID_THINKING_EFFORTS: frozenset[str] = frozenset({"minimal", "low", "medium", "high"})

_THINK_TAG_RE = re.compile(r"<think>.*?</think>\s*", re.IGNORECASE | re.DOTALL)


def _parse_optional_bool_env(raw: Optional[str]) -> Optional[bool]:
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value '{raw}' for LLM_ENABLE_THINKING.")


def _normalize_thinking_effort(raw: Optional[str]) -> Optional[str]:
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip().lower()
    if normalized not in VALID_THINKING_EFFORTS:
        raise ValueError(
            f"Unsupported thinking_effort '{raw}'. "
            f"Expected one of: {', '.join(sorted(VALID_THINKING_EFFORTS))}."
        )
    return normalized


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
    """OpenAI-compatible chat completions adapter with thinking controls and usage tracking."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        provider: str = "openai",
        enable_thinking: Optional[bool] = None,
        thinking_effort: Optional[str] = None,
        max_network_retries: int = 2,
        retry_backoff_seconds: float = 0.5,
        default_timeout_seconds: float = 30.0,
        default_max_tokens: Optional[int] = None,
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

        self._enable_thinking: Optional[bool] = (
            enable_thinking
            if enable_thinking is not None
            else _parse_optional_bool_env(os.getenv("LLM_ENABLE_THINKING"))
        )
        raw_effort = (
            thinking_effort
            if thinking_effort is not None
            else os.getenv("LLM_THINKING_EFFORT")
        )
        self._thinking_effort: Optional[str] = _normalize_thinking_effort(raw_effort)

        self._max_network_retries = max(0, min(int(max_network_retries), 5))
        self._retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self._default_timeout_seconds = max(1.0, float(default_timeout_seconds))
        self._default_max_tokens = default_max_tokens
        self._client = client
        self._sleep_fn = sleep_fn

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def enable_thinking(self) -> Optional[bool]:
        return self._enable_thinking

    @property
    def thinking_effort(self) -> Optional[str]:
        return self._thinking_effort

    def _is_deepseek_target(self) -> bool:
        haystack = " ".join(
            part.lower()
            for part in (self._provider, self._model, self._base_url or "")
        )
        return "deepseek" in haystack

    def _is_official_openai_target(self) -> bool:
        if not self._base_url:
            return not self._is_deepseek_target()
        return "api.openai.com" in self._base_url.lower()

    def _build_thinking_kwargs(
        self,
        *,
        enable_thinking: Optional[bool],
        thinking_effort: Optional[str],
    ) -> dict[str, Any]:
        """Build OpenAI / OpenAI-compatible thinking & reasoning_effort request kwargs."""
        effective_enable = (
            self._enable_thinking if enable_thinking is None else enable_thinking
        )
        effective_effort = (
            self._thinking_effort
            if thinking_effort is None
            else _normalize_thinking_effort(thinking_effort)
        )

        # Unspecified: do not inject extra params to preserve compatibility with plain models.
        if effective_enable is None and effective_effort is None:
            return {}

        kwargs: dict[str, Any] = {}
        extra_body: dict[str, Any] = {}
        is_deepseek = self._is_deepseek_target()
        is_official_openai = self._is_official_openai_target()

        if effective_enable is False:
            if is_deepseek:
                extra_body["thinking"] = {"type": "disabled"}
            elif not is_official_openai:
                extra_body["enable_thinking"] = False
            if extra_body:
                kwargs["extra_body"] = extra_body
            return kwargs

        # Thinking is enabled (explicitly True, or implicitly via thinking_effort).
        if effective_effort is not None:
            kwargs["reasoning_effort"] = effective_effort

        if effective_enable is True:
            if is_deepseek:
                extra_body["thinking"] = {"type": "enabled"}
            elif is_official_openai:
                kwargs.setdefault("reasoning_effort", "medium")
            else:
                extra_body["enable_thinking"] = True

        if extra_body:
            kwargs["extra_body"] = extra_body
        return kwargs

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
        # Restrict Accept-Encoding to gzip/deflate to avoid Brotli decoding TypeError on older brotli builds.
        kwargs: dict[str, Any] = {
            "api_key": self._api_key,
            "max_retries": 0,
            "timeout": self._default_timeout_seconds,
            "default_headers": {"Accept-Encoding": "gzip, deflate"},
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
        enable_thinking: Optional[bool] = None,
        thinking_effort: Optional[str] = None,
    ) -> LLMResponse:
        client = self._get_client()
        effective_timeout = max(0.1, float(timeout_seconds or self._default_timeout_seconds))
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        thinking_kwargs = self._build_thinking_kwargs(
            enable_thinking=enable_thinking,
            thinking_effort=thinking_effort,
        )

        last_exc: Optional[Exception] = None
        total_attempts = 1 + self._max_network_retries
        attempts_made = 0
        start_perf = time.perf_counter()

        for attempt_idx in range(total_attempts):
            attempts_made = attempt_idx + 1
            try:
                request_kwargs: dict[str, Any] = {
                    "model": self._model,
                    "messages": messages,
                    "temperature": temperature,
                    "timeout": effective_timeout,
                    **thinking_kwargs,
                }
                if self._default_max_tokens is not None:
                    request_kwargs["max_tokens"] = self._default_max_tokens
                raw_response = client.chat.completions.create(**request_kwargs)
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

        raise self._translate_error(last_exc, attempts=attempts_made)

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
        if content is None:
            return ""
        cleaned = _THINK_TAG_RE.sub("", str(content)).strip()
        return cleaned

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

    def _endpoint_host(self) -> str:
        """Return only the host of the effective endpoint so 403s can be traced.

        ``OPENAI_BASE_URL`` may come from the shell and silently shadow ``.env``
        (``--env-file`` uses ``load_dotenv(override=False)``), so surfacing the host
        is what makes "wrong provider configured" diagnosable from the error alone.
        """
        raw = self._base_url or "https://api.openai.com/v1"
        try:
            return urlparse(raw if "//" in raw else f"//{raw}").netloc or raw
        except ValueError:
            return raw

    def _translate_error(
        self, exc: Optional[Exception], *, attempts: int
    ) -> AdapterError:
        exc_type = type(exc).__name__ if exc is not None else "UnknownError"
        status_code = getattr(exc, "status_code", None) if exc is not None else None

        if exc_type == "AuthenticationError" or status_code == 401:
            msg = "LLM 服务认证失败，请检查 API Key 配置。"
        elif exc_type == "PermissionDeniedError" or status_code == 403:
            msg = (
                "LLM 服务拒绝访问（403）：请确认 OPENAI_BASE_URL 与 API Key 属于同一家服务商，"
                f"且该 Key 有权使用模型 {self._model}。"
            )
        elif exc_type == "PaymentRequiredError" or status_code == 402:
            msg = "LLM 账户余额不足（402），请充值后再试。"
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
            "endpoint": self._endpoint_host(),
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
