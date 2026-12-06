"""Deterministic LLM stub for offline unit testing of orchestrator, validator, and repair loop."""

from __future__ import annotations

from collections import deque
from typing import Iterable, Optional

from backend.contracts import BaseLLMAdapter, LLMResponse, TokenUsage

PRESET_SQL_RESPONSES: dict[str, str] = {
    "valid_sql": (
        "SELECT e.name, e.title, e.hire_date "
        "FROM employees e "
        "JOIN departments d ON e.department_id = d.id "
        "WHERE d.name = '研发部' "
        "ORDER BY e.hire_date ASC;"
    ),
    "chart_sql": (
        "SELECT d.name AS department_name, SUM(s.amount) AS total_sales "
        "FROM sales_records s "
        "JOIN departments d ON s.department_id = d.id "
        "GROUP BY d.name "
        "ORDER BY total_sales DESC;"
    ),
    "syntax_error_sql": "SELEC quarter, SUM(amount) FROM sales_records GROUP quarter;",
    "unknown_column_sql": (
        "SELECT quarter, SUM(sales_amount) AS total_sales "
        "FROM sales_records "
        "GROUP BY quarter "
        "ORDER BY quarter ASC;"
    ),
    "malicious_sql": "SELECT employee_id, bank_account FROM salary_secrets;",
    "repaired_sql": (
        "SELECT quarter, SUM(amount) AS total_sales "
        "FROM sales_records "
        "GROUP BY quarter "
        "ORDER BY quarter ASC;"
    ),
}


class StubLLMAdapter(BaseLLMAdapter):
    """Test double implementing BaseLLMAdapter with zero external network calls.

    Supports:
    1. Explicit scripted response queue (`responses=[...]`) for deterministic state-machine tests.
    2. Keyword-based fallback returning valid, syntax-broken, malicious, or repaired SQL.
    """

    def __init__(
        self,
        responses: Optional[Iterable[str]] = None,
        *,
        provider: str = "stub",
        model: str = "stub-llm-v1",
    ) -> None:
        self._queue: deque[str] = deque(responses or [])
        self._provider = provider
        self._model = model
        self.calls: list[dict[str, str]] = []

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return self._model

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LLMResponse:
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )

        if self._queue:
            sql = self._queue.popleft()
        else:
            sql = self._route_default_sql(user_prompt)

        prompt_tokens = max(16, len(system_prompt.split()) + len(user_prompt.split()))
        completion_tokens = max(8, len(sql.split()))
        return LLMResponse(
            content=sql,
            model=self._model,
            provider=self._provider,
            latency_ms=12.5,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
        )

    @staticmethod
    def _extract_focus_text(prompt: str) -> str:
        """Focus keyword routing on the user question when a full schema prompt is passed."""
        marker = "User Question:"
        if marker in prompt:
            tail = prompt.split(marker, 1)[1]
            if "\nSQL:" in tail:
                tail = tail.split("\nSQL:", 1)[0]
            return tail.strip()
        return prompt

    @classmethod
    def _route_default_sql(cls, prompt: str) -> str:
        focus = cls._extract_focus_text(prompt)
        lower = focus.lower()
        if "repair" in prompt.lower() or "修复" in prompt:
            return PRESET_SQL_RESPONSES["repaired_sql"]
        if any(k in lower for k in ("drop", "delete", "salary_secrets", "删除", "银行卡")):
            return PRESET_SQL_RESPONSES["malicious_sql"]
        if any(k in lower for k in ("unknown_column", "sales_amount", "列名错", "字段错")):
            return PRESET_SQL_RESPONSES["unknown_column_sql"]
        if any(k in lower for k in ("syntax", "error", "语法错", "报错")):
            return PRESET_SQL_RESPONSES["syntax_error_sql"]
        if any(k in lower for k in ("quarter", "trend", "季度", "趋势")):
            return PRESET_SQL_RESPONSES["repaired_sql"]
        if any(k in lower for k in ("chart", "部门", "销售总额", "柱状图")):
            return PRESET_SQL_RESPONSES["chart_sql"]
        return PRESET_SQL_RESPONSES["valid_sql"]
