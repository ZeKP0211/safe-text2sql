"""P0/P1 efficiency experiment: error-aware adaptive test-time compute.

Actions are chosen from cheap SQL-native signals (Validator error code + execution-result
agreement), not from gold answers:
- SECURITY_VIOLATION / QUERY_TIMEOUT -> STOP (never spend more calls)
- repairable error (syntax / unknown table/column / dialect) -> REPAIR with the weak model
- valid SQL on a "complex" question -> RESAMPLE K candidates; accept only if executions agree
- still invalid/uncertain -> ESCALATE to the strong model

Baselines: weak, strong, fixed repair (<=2), fixed cascade (invalid -> strong),
self-consistency K + strong fallback.

Modes:
- mock: deterministic weak/strong behaviour (invalid or semantic failure profiles) for tooling.
- real: two OpenAI-compatible models (`--weak-model`, `--strong-model`); requires
  OPENAI_API_KEY (and optional OPENAI_BASE_URL), same as the rest of the repo.
- dataset: course e-commerce benchmark (35) or BIRD dev subset.
- P1 schema linking: `--schema-linking` narrows the generation prompt to top-k tables
  (validators still use the full policy).

Usage:
    python -m backend.tests.eval.adaptive_runner --dataset ecommerce --llm mock --profile invalid
    python -m backend.tests.eval.adaptive_runner --dataset bird --bird-dir ... --llm real \
        --weak-model <small> --strong-model <large> --schema-linking --limit 100
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any, Optional

from backend.adapters.database import SQLiteAdapter
from backend.adapters.llm import OpenAILLMAdapter
from backend.config import SchemaPolicy, load_schema_policy
from backend.contracts import (
    BaseLLMAdapter,
    ExecutionResult,
    LLMResponse,
    QueryContext,
    QueryRequest,
    StageStatus,
    TokenUsage,
)
from backend.stages.executor import QueryExecutor
from backend.stages.generator import SQLGenerator
from backend.stages.presenter import ResultPresenter
from backend.stages.repairer import SQLRepairer
from backend.stages.validator import SQLValidator
from backend.tests.eval.cascade_pilot import HARD_CASES, SEMANTIC_VARIANTS
from backend.tests.eval.cases import EvalCase, load_bird_cases, load_ecommerce_cases
from backend.tests.eval.judge import JudgeConfig, compare_results
from backend.tests.eval.metrics import percentile, wilson_interval
from backend.tests.eval.schema_linking import prompt_token_estimate, select_schema
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BENCHMARK_PATH = Path(__file__).resolve().parent / "benchmark.json"
DEFAULT_OUT = PROJECT_ROOT / "docs" / "evaluation" / "runs" / "adaptive_pilot"

_SECURITY_OR_LIMIT = {"NON_SELECT_STATEMENT", "MULTI_STATEMENT_INJECTION", "FORBIDDEN_TABLE_ACCESS",
                      "FORBIDDEN_COLUMN_ACCESS", "SYSTEM_CATALOG_ACCESS", "DANGEROUS_SQL_SYNTAX",
                      "AUTHORIZER_DENIED", "QUERY_TIMEOUT"}
_COMPLEX_RE = re.compile(
    r"统计|汇总|平均|最高|最低|前\s*\d+|季度|月份|每年|半年|占比|分组|"
    r"\b(sum|count|avg|average|group\s+by|order\s+by|join|each|per|top|highest|lowest|"
    r"total|ratio|percentage|month|year|quarter|more\s+than|less\s+than)\b",
    re.IGNORECASE,
)
_QUESTION_RE = re.compile(r"User Question:\n(.*?)\n\nSQL:", re.S)
_REPAIR_QUESTION_RE = re.compile(r"Original User Question:\n(.*?)\n\nFailed SQL:", re.S)

# Chinese question terms must map to the English enum values stored in the DB; otherwise the
# benchmark penalizes correct SQL for using literals like '在售' instead of 'active'.
ECOMMERCE_VALUE_HINTS = {
    "products": "Column values: status = active (在售) / out_of_stock (缺货) / inactive (下架).",
    "orders": (
        "Column values: status = completed (已完成) / cancelled (已取消) / pending (待处理) / "
        "shipped (已发货); payment_method = alipay (支付宝) / credit_card (信用卡) / "
        "wechat (微信) / bank_transfer (银行转账)."
    ),
    "customers": "Column values: tier = VIP / Gold / Standard; region uses Chinese values such as 华东.",
    "shipments": "Column values: status = delivered (已签收) / in_transit (运输中).",
}


def is_complex_question(case: EvalCase) -> bool:
    """Deployable difficulty heuristic; does not use gold SQL or dataset difficulty labels."""
    return bool(_COMPLEX_RE.search(case.question))


def contract_violations(question: str, sql: str) -> list[str]:
    """Cheap SQL contract checks inspired by CHESS unit tests / LEVER execution verification.

    These are intentionally high-precision checks derived only from the question text:
    explicit status literals, top-N limits, and exact output labels.
    """
    lowered_sql = (sql or "").lower()
    question_text = question or ""
    violations: list[str] = []
    top_match = re.search(r"(?:前|top)\s*(\d+)", question_text, re.IGNORECASE)
    if top_match:
        limit = int(top_match.group(1))
        if not re.search(rf"(?<!\w)limit\s+{limit}(?!\w)", lowered_sql):
            violations.append(f"missing LIMIT {limit}")
    status_terms = {
        "已完成": "completed",
        "已取消": "cancelled",
        "在售": "active",
        "缺货": "out_of_stock",
        "下架": "inactive",
    }
    for term, literal in status_terms.items():
        if term in question_text and literal not in lowered_sql:
            violations.append(f"missing {literal} filter for '{term}'")
    for label in ("2025-H1", "2025-H2"):
        if label in question_text and label.lower() not in lowered_sql:
            violations.append(f"missing exact label {label}")
    return violations


@dataclass
class Attempt:
    sql: Optional[str]
    valid: bool
    correct: bool
    error_code: Optional[str]
    error_stage: Optional[str]
    signature: Optional[tuple]
    tool_ms: float


@dataclass
class Call:
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float


@dataclass
class Trial:
    case_id: str
    correct: bool = False
    status: str = "failed"
    error_code: Optional[str] = None
    weak_calls: int = 0
    strong_calls: int = 0
    repairs: int = 0
    resamples: int = 0
    weak_prompt_tokens: int = 0
    weak_completion_tokens: int = 0
    strong_prompt_tokens: int = 0
    strong_completion_tokens: int = 0
    model_latency_ms: list[float] = field(default_factory=list)
    tool_ms: list[float] = field(default_factory=list)
    prompt_tokens_full: int = 0
    prompt_tokens_used: int = 0
    escalated: bool = False
    stopped_security: bool = False
    final_sql: Optional[str] = None


class SimulatedTierAdapter(BaseLLMAdapter):
    """Deterministic weak/strong model used by mock runs."""

    def __init__(
        self,
        tier: str,
        cases: list[EvalCase],
        *,
        profile: str = "invalid",
        provider: str = "mock",
    ) -> None:
        self.tier = tier
        self.profile = profile
        self._by_question = {case.question: case for case in cases}
        self._by_id = {case.id: case for case in cases}
        self._sample_counter: dict[str, int] = {}
        self._provider = provider
        self._model = f"mock-{tier}-{profile}"

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return self._model

    def reset_samples(self) -> None:
        self._sample_counter.clear()

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LLMResponse:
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

    def _case_for(self, question: str) -> Optional[EvalCase]:
        return self._by_question.get(question.strip())

    def _generate(self, user_prompt: str) -> str:
        match = _QUESTION_RE.search(user_prompt)
        question = match.group(1) if match else ""
        case = self._case_for(question)
        if case is None:
            return "SELECT 1 AS value;"
        if self.tier == "strong" or case.id not in HARD_CASES:
            return case.gold_sql
        if self.profile == "invalid":
            return f"SELECT * FROM missing_table_{case.id};"
        variants = SEMANTIC_VARIANTS.get(case.id)
        if not variants:
            return case.gold_sql
        index = self._sample_counter.get(question, 0)
        self._sample_counter[question] = index + 1
        return variants[index % len(variants)]

    def _repair(self, user_prompt: str) -> str:
        match = _REPAIR_QUESTION_RE.search(user_prompt)
        question = match.group(1) if match else ""
        case = self._case_for(question)
        if case is None:
            return "UNREPAIRABLE"
        if self.tier == "strong":
            return case.gold_sql
        if self.profile == "invalid" and case.id in HARD_CASES:
            return case.gold_sql
        return "UNREPAIRABLE"


@dataclass
class Tier:
    label: str
    adapter: BaseLLMAdapter
    generator: SQLGenerator
    generator_sample: SQLGenerator
    repairer: SQLRepairer
    price_ratio: float = 1.0


class DBRuntime:
    """Heavy objects shared by all cases on one SQLite database."""

    def __init__(self, case: EvalCase, *, max_rows: int, timeout_s: float) -> None:
        self.adapter = SQLiteAdapter(
            case.db_path,
            policy=case.policy,
            default_max_rows=max_rows,
            default_timeout_seconds=timeout_s,
        )
        self.validator = SQLValidator(case.policy)
        self.executor = QueryExecutor(
            self.adapter, default_max_rows=max_rows, default_timeout_seconds=timeout_s
        )
        self.presenter = ResultPresenter()
        self.max_rows = max_rows
        self.timeout_s = timeout_s
        self.full_schema = self._apply_value_hints(self.adapter.get_schema(), case)
        self._expected: dict[str, ExecutionResult] = {}

    @staticmethod
    def _apply_value_hints(schema, case: EvalCase):
        if "ecommerce" not in (case.policy.database_name or "").lower() and "ecommerce" not in str(case.db_path).lower():
            return schema
        tables = []
        for table in schema.tables:
            hint = ECOMMERCE_VALUE_HINTS.get(table.name)
            if hint:
                tables.append(table.model_copy(update={"description": f"{table.description} {hint}".strip()}))
            else:
                tables.append(table)
        return schema.model_copy(update={"tables": tables})

    def expected(self, case: EvalCase) -> ExecutionResult:
        if case.id not in self._expected:
            self._expected[case.id] = self.adapter.execute_readonly(
                case.gold_sql, max_rows=self.max_rows, timeout_seconds=self.timeout_s
            )
        return self._expected[case.id]


class CaseRuntime:
    def __init__(
        self,
        case: EvalCase,
        db_runtime: DBRuntime,
        *,
        schema_linking: bool,
        top_k: int,
    ) -> None:
        self.case = case
        self.db = db_runtime
        self.full_schema = db_runtime.full_schema
        self.prompt_schema = (
            select_schema(self.full_schema, case.question, top_k=top_k)
            if schema_linking
            else self.full_schema
        )
        self.prompt_tokens_full = prompt_token_estimate(self.full_schema)
        self.prompt_tokens_used = prompt_token_estimate(self.prompt_schema)
        self.judge = JudgeConfig()
        self._expected = db_runtime.expected(case)

    def new_context(self) -> QueryContext:
        return QueryContext(
            request=QueryRequest(
                question=self.case.question,
                max_rows=self.db.max_rows,
            ),
            dialect=self.case.policy.dialect,
            schema_metadata=self.prompt_schema,
        )

    def verify(self, context: QueryContext, sql: str) -> Attempt:
        import time

        started = time.perf_counter()
        context.candidate_sql = sql
        context.validated_sql = None
        context.execution_result = None
        context.presentation = None
        context.last_error = None

        validation = self.db.validator.run(context)
        if validation.status != StageStatus.SUCCESS:
            return Attempt(
                sql, False, False,
                context.last_error.code.value if context.last_error else None,
                context.last_error.stage if context.last_error else None,
                None,
                (time.perf_counter() - started) * 1000.0,
            )
        execution = self.db.executor.run(context)
        if execution.status != StageStatus.SUCCESS:
            return Attempt(
                sql, False, False,
                context.last_error.code.value if context.last_error else None,
                context.last_error.stage if context.last_error else None,
                None,
                (time.perf_counter() - started) * 1000.0,
            )
        self.db.presenter.run(context)
        result = context.execution_result
        assert result is not None
        verdict = compare_results(
            result,
            self._expected,
            require_order=self.case.order_sensitive,
            cfg=self.judge,
        )
        return Attempt(
            sql, True, verdict.correct, None, None,
            self._signature(result),
            (time.perf_counter() - started) * 1000.0,
        )

    @staticmethod
    def _signature(result: ExecutionResult) -> tuple:
        columns = tuple(result.columns)
        rows = tuple(
            sorted(
                (tuple(row.get(column) for column in result.columns) for row in result.rows),
                key=repr,
            )
        )
        return (columns, rows, result.truncated)


class AdaptiveExperiment:
    def __init__(
        self,
        cases: list[EvalCase],
        tiers: dict[str, Tier],
        *,
        dataset: str,
        k: int,
        strong_price_ratio: float,
        schema_linking: bool,
        top_k: int,
        max_rows: int,
        timeout_s: float,
        profile: Optional[str],
        model_names: Optional[dict[str, str]] = None,
        strategies: Optional[list[str]] = None,
    ) -> None:
        self.cases = cases
        self.tiers = tiers
        self.dataset = dataset
        self.k = max(1, k)
        self.strong_price_ratio = max(1.0, strong_price_ratio)
        self.schema_linking = schema_linking
        self.top_k = top_k
        self.max_rows = max_rows
        self.timeout_s = timeout_s
        self.profile = profile
        self.model_names = model_names or {}
        self.strategies = strategies or [
            "weak", "strong", "fixed_repair", "fixed_cascade", "agreement", "adaptive", "contract"
        ]
        self._db_cache: dict[str, DBRuntime] = {}

    def _db_runtime(self, case: EvalCase) -> DBRuntime:
        key = str(case.db_path)
        if key not in self._db_cache:
            self._db_cache[key] = DBRuntime(case, max_rows=self.max_rows, timeout_s=self.timeout_s)
        return self._db_cache[key]

    # ------------------------------------------------------------------
    # Model calls
    # ------------------------------------------------------------------
    @staticmethod
    def _delta(before: TokenUsage, after: TokenUsage) -> Call:
        return Call(
            prompt_tokens=max(0, after.prompt_tokens - before.prompt_tokens),
            completion_tokens=max(0, after.completion_tokens - before.completion_tokens),
            latency_ms=0.0,
        )

    def _generate(
        self,
        tier: Tier,
        runtime: CaseRuntime,
        context: QueryContext,
        trial: Trial,
        *,
        sample: bool = False,
    ) -> Attempt:
        before = context.token_usage
        generator = tier.generator_sample if sample else tier.generator
        result = generator.run(context)
        delta = self._delta(before, context.token_usage)
        if tier.label == "weak":
            trial.weak_calls += 1
            trial.weak_prompt_tokens += delta.prompt_tokens
            trial.weak_completion_tokens += delta.completion_tokens
        else:
            trial.strong_calls += 1
            trial.strong_prompt_tokens += delta.prompt_tokens
            trial.strong_completion_tokens += delta.completion_tokens
        trial.model_latency_ms.append(float(result.metadata.get("latency_ms", 0.0)))
        if result.status != StageStatus.SUCCESS or not context.candidate_sql:
            return Attempt(
                None, False, False,
                context.last_error.code.value if context.last_error else None,
                context.last_error.stage if context.last_error else None,
                None, 0.0,
            )
        attempt = runtime.verify(context, context.candidate_sql)
        trial.tool_ms.append(attempt.tool_ms)
        return attempt

    def _repair(
        self,
        tier: Tier,
        runtime: CaseRuntime,
        context: QueryContext,
        trial: Trial,
    ) -> Optional[Attempt]:
        if context.last_error is None or not context.candidate_sql:
            return None
        before = context.token_usage
        result = tier.repairer.run(context)
        delta = self._delta(before, context.token_usage)
        if tier.label == "weak":
            trial.weak_calls += 1
            trial.weak_prompt_tokens += delta.prompt_tokens
            trial.weak_completion_tokens += delta.completion_tokens
        else:
            trial.strong_calls += 1
            trial.strong_prompt_tokens += delta.prompt_tokens
            trial.strong_completion_tokens += delta.completion_tokens
        trial.repairs += 1
        trial.model_latency_ms.append(float(result.metadata.get("latency_ms", 0.0)))
        if result.status != StageStatus.SUCCESS or not context.candidate_sql:
            return None
        attempt = runtime.verify(context, context.candidate_sql)
        trial.tool_ms.append(attempt.tool_ms)
        return attempt

    @staticmethod
    def _safe_stop(error_code: Optional[str]) -> bool:
        return error_code in _SECURITY_OR_LIMIT or error_code in {"LLM_ERROR", "INTERNAL_ERROR"}

    @staticmethod
    def _repairable(context: QueryContext) -> bool:
        return bool(context.last_error and context.last_error.is_repairable)

    def _strong_fallback(
        self,
        runtime: CaseRuntime,
        context: QueryContext,
        trial: Trial,
    ) -> Attempt:
        trial.escalated = True
        return self._generate(self.tiers["strong"], runtime, context, trial, sample=False)

    def _finish(self, trial: Trial, attempt: Attempt, context: QueryContext) -> Trial:
        trial.correct = attempt.correct
        if attempt.valid:
            trial.status = "success"
        elif attempt.error_code in _SECURITY_OR_LIMIT:
            trial.status = "blocked"
        else:
            trial.status = "failed"
        trial.error_code = attempt.error_code
        trial.final_sql = attempt.sql
        return trial

    # ------------------------------------------------------------------
    # Strategies
    # ------------------------------------------------------------------
    def _run_weak(self, runtime: CaseRuntime, trial: Trial) -> Trial:
        context = runtime.new_context()
        attempt = self._generate(self.tiers["weak"], runtime, context, trial)
        return self._finish(trial, attempt, context)

    def _run_strong(self, runtime: CaseRuntime, trial: Trial) -> Trial:
        context = runtime.new_context()
        attempt = self._generate(self.tiers["strong"], runtime, context, trial)
        return self._finish(trial, attempt, context)

    def _run_fixed_repair(self, runtime: CaseRuntime, trial: Trial) -> Trial:
        context = runtime.new_context()
        attempt = self._generate(self.tiers["weak"], runtime, context, trial)
        for _ in range(2):
            if attempt.valid or self._safe_stop(attempt.error_code) or not self._repairable(context):
                break
            repaired = self._repair(self.tiers["weak"], runtime, context, trial)
            if repaired is None:
                break
            attempt = repaired
        return self._finish(trial, attempt, context)

    def _run_cascade(self, runtime: CaseRuntime, trial: Trial) -> Trial:
        context = runtime.new_context()
        attempt = self._generate(self.tiers["weak"], runtime, context, trial)
        if not attempt.valid and not self._safe_stop(attempt.error_code):
            attempt = self._strong_fallback(runtime, context, trial)
        return self._finish(trial, attempt, context)

    def _run_agreement(self, runtime: CaseRuntime, trial: Trial) -> Trial:
        context = runtime.new_context()
        attempts: list[Attempt] = []
        for index in range(self.k):
            attempt = self._generate(
                self.tiers["weak"], runtime, context, trial, sample=index > 0
            )
            attempts.append(attempt)
            trial.resamples += int(index > 0)
            if self._safe_stop(attempt.error_code):
                break
        if attempts and self._safe_stop(attempts[-1].error_code):
            return self._finish(trial, attempts[-1], context)
        signatures = {attempt.signature for attempt in attempts}
        unanimous = (
            len(attempts) == self.k
            and all(attempt.valid for attempt in attempts)
            and len(signatures) == 1
            and None not in signatures
        )
        if not unanimous:
            attempt = self._strong_fallback(runtime, context, trial)
        else:
            attempt = attempts[0]
        return self._finish(trial, attempt, context)

    def _run_adaptive(self, runtime: CaseRuntime, trial: Trial) -> Trial:
        context = runtime.new_context()
        attempt = self._generate(self.tiers["weak"], runtime, context, trial)

        if not attempt.valid:
            if self._safe_stop(attempt.error_code):
                trial.stopped_security = attempt.error_code in _SECURITY_OR_LIMIT
                return self._finish(trial, attempt, context)
            if self._repairable(context):
                repaired = self._repair(self.tiers["weak"], runtime, context, trial)
                if repaired is not None and repaired.valid:
                    return self._finish(trial, repaired, context)
                attempt = repaired if repaired is not None else attempt
                if attempt.valid:
                    return self._finish(trial, attempt, context)
                if self._safe_stop(attempt.error_code):
                    return self._finish(trial, attempt, context)
            attempt = self._strong_fallback(runtime, context, trial)
            return self._finish(trial, attempt, context)

        # Valid SQL: on complex questions, spend extra weak samples to catch semantic errors.
        if not is_complex_question(runtime.case):
            return self._finish(trial, attempt, context)

        attempts = [attempt]
        for index in range(1, self.k):
            sample = self._generate(
                self.tiers["weak"], runtime, context, trial, sample=True
            )
            attempts.append(sample)
            trial.resamples += 1
            if self._safe_stop(sample.error_code):
                return self._finish(trial, sample, context)
        signatures = {item.signature for item in attempts}
        unanimous = (
            len(attempts) == self.k
            and all(item.valid for item in attempts)
            and len(signatures) == 1
            and None not in signatures
        )
        if unanimous:
            return self._finish(trial, attempts[0], context)
        attempt = self._strong_fallback(runtime, context, trial)
        return self._finish(trial, attempt, context)

    def _regenerate_with_contract(
        self,
        runtime: CaseRuntime,
        context: QueryContext,
        trial: Trial,
        violations: list[str],
    ) -> Attempt:
        original_question = context.request.question
        before = context.token_usage
        context.request.question = original_question + "\n\nHard constraints: " + "; ".join(violations) + "."
        context.candidate_sql = None
        context.validated_sql = None
        context.last_error = None
        result = self.tiers["weak"].generator.run(context)
        delta = self._delta(before, context.token_usage)
        trial.weak_calls += 1
        trial.weak_prompt_tokens += delta.prompt_tokens
        trial.weak_completion_tokens += delta.completion_tokens
        trial.model_latency_ms.append(float(result.metadata.get("latency_ms", 0.0)))
        context.request.question = original_question
        if result.status != StageStatus.SUCCESS or not context.candidate_sql:
            return Attempt(None, False, False,
                           context.last_error.code.value if context.last_error else None,
                           context.last_error.stage if context.last_error else None, None, 0.0)
        attempt = runtime.verify(context, context.candidate_sql)
        trial.tool_ms.append(attempt.tool_ms)
        return attempt

    def _run_contract(self, runtime: CaseRuntime, trial: Trial) -> Trial:
        """Verifier-gated early exit: accept the first weakly generated SQL that passes
        validator + executor + cheap question/SQL contract checks. Only repair/resample or
        escalate when a concrete contract violation or execution error is observed.
        """
        context = runtime.new_context()
        attempt = self._generate(self.tiers["weak"], runtime, context, trial)
        if not attempt.valid:
            if self._safe_stop(attempt.error_code):
                trial.stopped_security = attempt.error_code in _SECURITY_OR_LIMIT
                return self._finish(trial, attempt, context)
            if self._repairable(context):
                repaired = self._repair(self.tiers["weak"], runtime, context, trial)
                if repaired is not None:
                    attempt = repaired
            if not attempt.valid:
                attempt = self._strong_fallback(runtime, context, trial)
                return self._finish(trial, attempt, context)

        violations = contract_violations(runtime.case.question, attempt.sql or "")
        if not violations:
            return self._finish(trial, attempt, context)

        repaired = self._regenerate_with_contract(runtime, context, trial, violations)
        if repaired.valid and not contract_violations(runtime.case.question, repaired.sql or ""):
            return self._finish(trial, repaired, context)
        if repaired.valid:
            attempt = self._strong_fallback(runtime, context, trial)
        else:
            attempt = repaired if repaired.error_code else self._strong_fallback(runtime, context, trial)
        return self._finish(trial, attempt, context)

    def _run_strategy(self, name: str) -> dict[str, Any]:
        trials: list[Trial] = []
        for case in self.cases:
            for tier in self.tiers.values():
                if hasattr(tier.adapter, "reset_samples"):
                    tier.adapter.reset_samples()  # type: ignore[attr-defined]
            runtime = CaseRuntime(
                case,
                self._db_runtime(case),
                schema_linking=self.schema_linking,
                top_k=self.top_k,
            )
            trial = Trial(
                case_id=case.id,
                prompt_tokens_full=runtime.prompt_tokens_full,
                prompt_tokens_used=runtime.prompt_tokens_used,
            )
            if name == "weak":
                trials.append(self._run_weak(runtime, trial))
            elif name == "strong":
                trials.append(self._run_strong(runtime, trial))
            elif name == "fixed_repair":
                trials.append(self._run_fixed_repair(runtime, trial))
            elif name == "fixed_cascade":
                trials.append(self._run_cascade(runtime, trial))
            elif name == "agreement":
                trials.append(self._run_agreement(runtime, trial))
            elif name == "adaptive":
                trials.append(self._run_adaptive(runtime, trial))
            elif name == "contract":
                trials.append(self._run_contract(runtime, trial))
            else:
                raise ValueError(f"unknown strategy: {name}")
        return self._summarize(name, trials)

    def _summarize(self, name: str, trials: list[Trial]) -> dict[str, Any]:
        n = len(trials)
        correct = sum(1 for trial in trials if trial.correct)
        low, high = wilson_interval(correct, n)
        weak_prompt = sum(trial.weak_prompt_tokens for trial in trials)
        weak_completion = sum(trial.weak_completion_tokens for trial in trials)
        strong_prompt = sum(trial.strong_prompt_tokens for trial in trials)
        strong_completion = sum(trial.strong_completion_tokens for trial in trials)
        weak_tokens = weak_prompt + weak_completion
        strong_tokens = strong_prompt + strong_completion
        model_latencies = [value for trial in trials for value in trial.model_latency_ms]
        tool_latencies = [value for trial in trials for value in trial.tool_ms]
        return {
            "strategy": name,
            "n": n,
            "correct": correct,
            "accuracy": round(correct / n, 4) if n else None,
            "accuracy_ci95": [None if low is None else round(low, 4), None if high is None else round(high, 4)],
            "weak_calls": sum(trial.weak_calls for trial in trials),
            "strong_calls": sum(trial.strong_calls for trial in trials),
            "repairs": sum(trial.repairs for trial in trials),
            "resamples": sum(trial.resamples for trial in trials),
            "escalations": sum(1 for trial in trials if trial.escalated),
            "weak_tokens": weak_tokens,
            "strong_tokens": strong_tokens,
            "cost_units": round(weak_tokens * 1.0 + strong_tokens * self.strong_price_ratio, 1),
            "tool_ms_mean": round(mean(tool_latencies), 3) if tool_latencies else None,
            "tool_ms_p95": round(percentile(tool_latencies, 95), 3) if tool_latencies else None,
            "model_ms_mean": round(mean(model_latencies), 3) if model_latencies else None,
            "model_ms_p95": round(percentile(model_latencies, 95), 3) if model_latencies else None,
            "prompt_tokens_full_mean": round(mean([t.prompt_tokens_full for t in trials]), 1) if trials else None,
            "prompt_tokens_used_mean": round(mean([t.prompt_tokens_used for t in trials]), 1) if trials else None,
            "schema_linking": self.schema_linking,
            "trials": [trial.__dict__ for trial in trials],
        }

    def run(self) -> dict[str, Any]:
        results = [self._run_strategy(name) for name in self.strategies]
        return {
            "dataset": self.dataset,
            "profile": self.profile,
            "n": len(self.cases),
            "k": self.k,
            "strong_price_ratio": self.strong_price_ratio,
            "schema_linking": self.schema_linking,
            "strategies": self.strategies,
            "model_names": self.model_names,
            "caveat": (
                "mock profile: deterministic weak/strong behaviour; real validator/executor, "
                "but accuracy/cost are NOT real-model claims."
                if self.profile
                else "real-model run"
            ),
            "results": [{key: value for key, value in result.items() if key != "trials"} for result in results],
            "per_case": {result["strategy"]: result["trials"] for result in results},
        }


def build_tiers(
    cases: list[EvalCase],
    *,
    llm_mode: str,
    profile: str,
    weak_model: Optional[str],
    strong_model: Optional[str],
    strong_price_ratio: float,
    policy_for_redaction: SchemaPolicy,
) -> tuple[dict[str, Tier], dict[str, str]]:
    redact_terms = list(policy_for_redaction.forbidden_tables) + [
        column for columns in policy_for_redaction.forbidden_columns.values() for column in columns
    ]
    tiers: dict[str, Tier] = {}
    model_names: dict[str, str] = {}
    for label, model in (("weak", weak_model), ("strong", strong_model)):
        model = model or os.getenv(f"{label.upper()}_MODEL") or None
        if llm_mode == "mock":
            adapter: BaseLLMAdapter = SimulatedTierAdapter(
                label, cases, profile=profile, provider="mock"
            )
        else:
            if not os.getenv("OPENAI_API_KEY", "").strip():
                raise SystemExit("real mode requires OPENAI_API_KEY")
            adapter = OpenAILLMAdapter(
                model=model,
                default_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "768")),
                enable_thinking=(
                    True
                    if os.getenv("LLM_ENABLE_THINKING", "0").strip().lower() in {"1", "true", "yes"}
                    else False
                ),
            )
            model_names[label] = adapter.model_name
        tiers[label] = Tier(
            label=label,
            adapter=adapter,
            generator=SQLGenerator(adapter, temperature=0.0),
            generator_sample=SQLGenerator(adapter, temperature=0.7),
            repairer=SQLRepairer(adapter, temperature=0.0, redact_terms=redact_terms),
            price_ratio=1.0 if label == "weak" else strong_price_ratio,
        )
    return tiers, model_names


def write_outputs(payload: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "summary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["strategy", "n", "correct", "accuracy", "ci_low", "ci_high", "weak_calls", "strong_calls",
             "repairs", "resamples", "escalations", "weak_tokens", "strong_tokens", "cost_units",
             "tool_ms_mean", "model_ms_mean", "prompt_tokens_full_mean", "prompt_tokens_used_mean"]
        )
        for item in payload["results"]:
            writer.writerow(
                [item["strategy"], item["n"], item["correct"], item["accuracy"],
                 item["accuracy_ci95"][0], item["accuracy_ci95"][1], item["weak_calls"],
                 item["strong_calls"], item["repairs"], item["resamples"], item["escalations"],
                 item["weak_tokens"], item["strong_tokens"], item["cost_units"],
                 item["tool_ms_mean"], item["model_ms_mean"], item["prompt_tokens_full_mean"],
                 item["prompt_tokens_used_mean"]]
            )
    with (out_dir / "per_case.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["strategy", "case_id", "correct", "status", "error_code", "weak_calls",
                         "strong_calls", "repairs", "resamples", "escalated", "prompt_full", "prompt_used", "final_sql"])
        for strategy, trials in payload["per_case"].items():
            for trial in trials:
                writer.writerow([strategy, trial["case_id"], int(trial["correct"]), trial["status"],
                                 trial["error_code"] or "", trial["weak_calls"], trial["strong_calls"],
                                 trial["repairs"], trial["resamples"], int(trial["escalated"]),
                                 trial["prompt_tokens_full"], trial["prompt_tokens_used"],
                                 trial.get("final_sql") or ""])


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Error-aware adaptive test-time compute (P0/P1)")
    parser.add_argument("--dataset", choices=["ecommerce", "bird"], default="ecommerce")
    parser.add_argument("--bird-dir", default=None)
    parser.add_argument("--benchmark", default=str(DEFAULT_BENCHMARK_PATH))
    parser.add_argument("--db", default=str(DEFAULT_BENCHMARK_DB_PATH))
    parser.add_argument("--policy", default=str(DEFAULT_BENCHMARK_POLICY_PATH))
    parser.add_argument("--difficulty", default="")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--llm", choices=["mock", "real"], default="mock")
    parser.add_argument("--profile", choices=["invalid", "semantic"], default="invalid")
    parser.add_argument("--weak-model", default=None)
    parser.add_argument("--strong-model", default=None)
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--strong-ratio", type=float, default=10.0)
    parser.add_argument("--schema-linking", action="store_true")
    parser.add_argument("--strategies", default="weak,strong,fixed_repair,fixed_cascade,agreement,adaptive,contract")
    parser.add_argument("--case-ids", default="")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--max-rows", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> None:
    args = parse_args(argv)
    if args.max_rows is None:
        args.max_rows = 1000 if args.dataset == "bird" else 100
    if args.dataset == "bird":
        if not args.bird_dir:
            raise SystemExit("--bird-dir is required for --dataset bird")
        difficulties = {item.strip().lower() for item in args.difficulty.split(",") if item.strip()} or None
        cases = load_bird_cases(Path(args.bird_dir), limit=args.limit, difficulties=difficulties)
    else:
        cases = load_ecommerce_cases(
            Path(args.benchmark), db_path=Path(args.db), policy_path=Path(args.policy), limit=args.limit
        )

    if args.case_ids:
        wanted = {item.strip() for item in args.case_ids.split(",") if item.strip()}
        cases = [case for case in cases if case.id in wanted]
        if not cases:
            raise SystemExit("--case-ids matched no cases")
    strategies = [item.strip() for item in args.strategies.split(",") if item.strip()]
    tiers, model_names = build_tiers(
        cases,
        llm_mode=args.llm,
        profile=args.profile,
        weak_model=args.weak_model,
        strong_model=args.strong_model,
        strong_price_ratio=args.strong_ratio,
        policy_for_redaction=cases[0].policy if cases else load_schema_policy(args.policy),
    )
    experiment = AdaptiveExperiment(
        cases,
        tiers,
        dataset=args.dataset,
        k=args.k,
        strong_price_ratio=args.strong_ratio,
        schema_linking=args.schema_linking,
        top_k=args.top_k,
        max_rows=args.max_rows,
        timeout_s=args.timeout,
        profile=args.profile if args.llm == "mock" else None,
        model_names=model_names,
        strategies=strategies,
    )
    payload = experiment.run()
    write_outputs(payload, Path(args.out))
    print(f"dataset={args.dataset} n={payload['n']} schema_linking={args.schema_linking} "
          f"profile={payload['profile']} -> {args.out}")
    print(f"{'strategy':<14} {'acc':>7} {'weak':>5} {'strong':>6} {'repair':>6} {'resample':>8} {'cost':>10}")
    for item in payload["results"]:
        print(f"{item['strategy']:<14} {item['accuracy']:>7} {item['weak_calls']:>5} "
              f"{item['strong_calls']:>6} {item['repairs']:>6} {item['resamples']:>8} {item['cost_units']:>10}")


if __name__ == "__main__":
    main()
