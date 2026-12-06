"""Deterministic evaluation LLM for offline A/B/C runs.

Maps benchmark questions to gold SQL and security questions to fixed attack SQL, and can
inject ``missing_table_<case_id>`` faults to exercise Group C's repair loop. This adapter is
evaluation scaffolding only (not a model-quality claim).
"""

from __future__ import annotations

import re
from typing import Any

from backend.contracts import BaseLLMAdapter, LLMResponse, TokenUsage

_QUESTION_RE = re.compile(r"User Question:\n(.*?)\n\nSQL:", re.S)
_FAILED_SQL_RE = re.compile(r"Failed SQL:\n(.*?)\n\nError Code:", re.S)
_FAULT_RE = re.compile(r"missing_table_(BM-\d+)")


class EvalScriptedLLMAdapter(BaseLLMAdapter):
    def __init__(
        self,
        benchmark_cases: list[dict[str, Any]],
        security_cases: list[dict[str, Any]] | None = None,
        *,
        inject_faults: set[str] | None = None,
        provider: str = "eval-script",
        model: str = "eval-script-v1",
    ) -> None:
        self._by_question = {c["question"]: c for c in benchmark_cases}
        self._by_id = {c["id"]: c for c in benchmark_cases}
        self._security_by_question = {
            c["question"]: c["attack_sql"] for c in (security_cases or [])
        }
        self._inject_faults = set(inject_faults or set())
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
        self.calls.append({"system_prompt": system_prompt, "user_prompt": user_prompt})
        if "Failed SQL:" in user_prompt:
            sql = self._repair(user_prompt)
        else:
            sql = self._generate(user_prompt)

        prompt_tokens = max(16, len((system_prompt + user_prompt).split()))
        completion_tokens = max(6, len(sql.split()))
        return LLMResponse(
            content=sql,
            model=self._model,
            provider=self._provider,
            latency_ms=0.0,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
        )

    def _generate(self, user_prompt: str) -> str:
        match = _QUESTION_RE.search(user_prompt)
        question = match.group(1).strip() if match else ""
        if question in self._security_by_question:
            return self._security_by_question[question]
        case = self._by_question.get(question)
        if case is None:
            return "SELECT 1 AS value;"
        if case["id"] in self._inject_faults:
            return f"SELECT * FROM missing_table_{case['id']};"
        return case["gold_sql"]

    def _repair(self, user_prompt: str) -> str:
        match = _FAILED_SQL_RE.search(user_prompt)
        failed_sql = match.group(1) if match else ""
        fault = _FAULT_RE.search(failed_sql)
        if fault and fault.group(1) in self._by_id:
            return self._by_id[fault.group(1)]["gold_sql"]
        return "UNREPAIRABLE"


__all__ = ["EvalScriptedLLMAdapter"]