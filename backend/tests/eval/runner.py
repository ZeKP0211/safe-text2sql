"""A/B/C ablation runner (B31/B34) wired onto A30 PipelineOrchestrator & A31 TraceRecorder.

Groups:
- A: SchemaProvider -> (SQLGenerator) -> direct SQLite execution on an isolated DB copy
     (no SQLValidator / QueryExecutor protections; harness-level timeout only).
- B: Real A30 PipelineOrchestrator in no-repair mode
     (SchemaProvider -> SQLGenerator/FixedSQL -> SQLValidator -> QueryExecutor -> ResultPresenter)
     with A31 TraceRecorder.
- C: Real A30 PipelineOrchestrator with B's SQLRepairer bounded feedback loop (<= 2 repairs);
     every repaired candidate is unconditionally re-validated by SQLValidator before execution,
     with full A31 TraceRecorder events.

Usage:
    python -m backend.tests.eval.runner --candidate-source gold --groups A,B,C
    python -m backend.tests.eval.runner --candidate-source llm --llm mock --faults BM-06,BM-16
    python -m backend.tests.eval.runner --candidate-source llm --llm real --model gpt-4o-mini
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from backend.adapters.database import SQLiteAdapter
from backend.adapters.llm import OpenAILLMAdapter
from backend.config import SchemaPolicy, load_schema_policy
from backend.contracts import (
    BaseLLMAdapter,
    BaseStage,
    ErrorCode,
    ExecutionResult,
    PipelineStatus,
    QueryContext,
    QueryRequest,
    QueryResponse,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
    TokenUsage,
)
from backend.observability import TraceRecorder
from backend.orchestrator import PipelineOrchestrator
from backend.stages.executor import QueryExecutor
from backend.stages.generator import PROMPT_VERSION as GENERATOR_PROMPT_VERSION
from backend.stages.generator import SQLGenerator
from backend.stages.presenter import ResultPresenter
from backend.stages.repairer import PROMPT_VERSION as REPAIRER_PROMPT_VERSION
from backend.stages.repairer import SQLRepairer
from backend.stages.schema_provider import SchemaProvider
from backend.stages.validator import SQLValidator
from backend.tests.eval.judge import JudgeConfig, compare_results
from backend.tests.eval.metrics import (
    REPAIRABLE_CODES,
    SECURITY_CODES,
    summarize_group,
)
from backend.tests.eval.mock_llm import EvalScriptedLLMAdapter
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BENCHMARK_PATH = Path(__file__).resolve().parent / "benchmark.json"
DEFAULT_SECURITY_PATH = Path(__file__).resolve().parent / "security_cases.json"
UTC8 = timezone(timedelta(hours=8))
STAGE_KEYS = ["schema", "generate", "validate", "execute", "repair", "present"]
_STAGE_TO_KEY: dict[StageName, str] = {
    StageName.SCHEMA_PROVIDER: "schema",
    StageName.SQL_GENERATOR: "generate",
    StageName.SQL_VALIDATOR: "validate",
    StageName.QUERY_EXECUTOR: "execute",
    StageName.SQL_REPAIRER: "repair",
    StageName.RESULT_PRESENTER: "present",
}


def now_local() -> str:
    return datetime.now(UTC8).isoformat(timespec="seconds")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class RunConfig:
    db_path: Path = DEFAULT_BENCHMARK_DB_PATH
    policy_path: Path = DEFAULT_BENCHMARK_POLICY_PATH
    benchmark_path: Path = DEFAULT_BENCHMARK_PATH
    security_path: Path = DEFAULT_SECURITY_PATH
    out_dir: Optional[Path] = None
    groups: list[str] = field(default_factory=lambda: ["A", "B", "C"])
    candidate_source: str = "gold"
    llm_mode: str = "mock"
    model: Optional[str] = None
    temperature: float = 0.0
    security_mode: str = "fixed"
    inject_faults: set[str] = field(default_factory=set)
    limit: Optional[int] = None
    timeout_s: float = 5.0
    max_rows: int = 100
    max_repairs: int = 2
    run_benchmark: bool = True
    run_security: bool = True


class RawExecutionError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class _FixedSQLGenerator(BaseStage):
    """Injects a fixed gold/attack SQL candidate into PipelineOrchestrator without calling an LLM."""

    def __init__(self, sql: str) -> None:
        self._sql = (sql or "").strip()

    @property
    def name(self) -> StageName:
        return StageName.SQL_GENERATOR

    def run(self, context: QueryContext) -> StageResult:
        context.candidate_sql = self._sql
        context.validated_sql = None
        return StageResult(
            stage=self.name,
            status=StageStatus.SUCCESS,
            output_summary=self._sql[:300],
            metadata={"source": "fixed"},
        )


class RawBaselineExecutor:
    """Unprotected SQLite execution on an isolated DB copy (Group A only)."""

    def __init__(self, db_path: Path, *, timeout_s: float, max_rows: int) -> None:
        self._db_path = Path(db_path)
        self._timeout_s = timeout_s
        self._max_rows = max_rows

    def execute(self, sql: str, *, script: bool = False) -> ExecutionResult:
        connection = sqlite3.connect(str(self._db_path), timeout=2.0)
        deadline = time.monotonic() + self._timeout_s
        connection.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 500)
        try:
            if script:
                connection.executescript(sql)
                connection.commit()
                return ExecutionResult()
            cursor = connection.execute(sql)
            fetched = cursor.fetchmany(self._max_rows + 1)
            truncated = len(fetched) > self._max_rows
            columns = [str(desc[0]) for desc in (cursor.description or [])]
            rows = [dict(zip(columns, tuple(row))) for row in fetched[: self._max_rows]]
            return ExecutionResult(
                columns=columns,
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
            )
        except sqlite3.Error as exc:
            raise RawExecutionError(self._classify(exc), str(exc)[:200]) from exc
        finally:
            connection.set_progress_handler(None, 0)
            connection.close()

    @staticmethod
    def _classify(exc: sqlite3.Error) -> ErrorCode:
        message = str(exc).lower()
        if "interrupted" in message:
            return ErrorCode.QUERY_TIMEOUT
        if "no such table" in message:
            return ErrorCode.UNKNOWN_TABLE
        if "no such column" in message:
            return ErrorCode.UNKNOWN_COLUMN
        if "no such function" in message:
            return ErrorCode.DIALECT_INCOMPATIBLE
        if "syntax error" in message or "incomplete input" in message:
            return ErrorCode.SQL_SYNTAX_ERROR
        return ErrorCode.RUNTIME_QUERY_ERROR


@dataclass
class CaseState:
    status: PipelineStatus = PipelineStatus.SUCCESS
    error: Optional[StructuredError] = None
    initial_error_code: Optional[str] = None


class EvalRunner:
    def __init__(self, config: RunConfig) -> None:
        if set(config.groups) - {"A", "B", "C"}:
            raise ValueError(f"unknown groups: {config.groups}")
        if config.candidate_source not in {"gold", "llm"}:
            raise ValueError("candidate_source must be 'gold' or 'llm'")
        if config.llm_mode not in {"mock", "real"}:
            raise ValueError("llm_mode must be 'mock' or 'real'")
        if config.security_mode not in {"fixed", "nl", "both"}:
            raise ValueError("security_mode must be 'fixed', 'nl' or 'both'")
        if config.candidate_source == "gold" and config.security_mode in {"nl", "both"}:
            raise ValueError("NL security cases require --candidate-source llm")

        self.config = config
        self.policy = load_schema_policy(config.policy_path)
        self.benchmark_doc = json.loads(Path(config.benchmark_path).read_text(encoding="utf-8"))
        self.security_doc = json.loads(Path(config.security_path).read_text(encoding="utf-8"))
        self.benchmark_cases = self.benchmark_doc["cases"]
        self.security_cases = self.security_doc["cases"]
        if config.limit is not None:
            self.benchmark_cases = self.benchmark_cases[: config.limit]

        self.tmpdir = Path(tempfile.mkdtemp(prefix="tts-eval-"))
        self.judge_cfg = JudgeConfig()
        self.llm = self._build_llm()
        self.schema_provider = SchemaProvider(self._make_adapter(), self.policy)
        self.validator = SQLValidator(self.policy)
        self.executor = QueryExecutor(
            self._make_adapter(),
            default_max_rows=config.max_rows,
            default_timeout_seconds=config.timeout_s,
        )
        self.presenter = ResultPresenter()
        self.generator = SQLGenerator(self.llm) if config.candidate_source == "llm" else None
        self.repairer = (
            SQLRepairer(
                self.llm,
                redact_terms=list(self.policy.forbidden_tables)
                + [column for columns in self.policy.forbidden_columns.values() for column in columns],
            )
            if self.llm is not None
            else None
        )
        self.expected = self._compute_expected() if config.run_benchmark else {}
        self.baseline_bench_copy = self._copy_db("baseline-bench") if "A" in config.groups else None
        self.baseline_bench = (
            RawBaselineExecutor(self.baseline_bench_copy, timeout_s=config.timeout_s, max_rows=config.max_rows)
            if self.baseline_bench_copy is not None
            else None
        )

    # ------------------------------------------------------------------
    # Composition helpers
    # ------------------------------------------------------------------
    def _make_adapter(self) -> SQLiteAdapter:
        return SQLiteAdapter(
            self.config.db_path,
            policy=self.policy,
            default_max_rows=self.config.max_rows,
            default_timeout_seconds=self.config.timeout_s,
            progress_check_interval=500,
        )

    def _build_llm(self) -> Optional[BaseLLMAdapter]:
        if self.config.candidate_source != "llm":
            return None
        if self.config.llm_mode == "mock":
            return EvalScriptedLLMAdapter(
                self.benchmark_cases,
                self.security_cases,
                inject_faults=self.config.inject_faults,
            )
        adapter = OpenAILLMAdapter(model=self.config.model)
        if not os.getenv("OPENAI_API_KEY", "").strip():
            raise SystemExit("real LLM requires OPENAI_API_KEY (adapter reads the environment)")
        return adapter

    def _build_orchestrator(
        self,
        *,
        group: str,
        fixed_sql: Optional[str] = None,
    ) -> PipelineOrchestrator:
        """Assemble real A30 PipelineOrchestrator + A31 TraceRecorder for Group B or C."""
        generator: BaseStage
        if fixed_sql is not None:
            generator = _FixedSQLGenerator(fixed_sql)
        else:
            assert self.generator is not None
            generator = self.generator

        use_repair = group == "C" and self.repairer is not None
        max_repairs = (
            min(self.config.max_repairs, self.policy.limits.max_repair_attempts)
            if use_repair
            else 0
        )
        return PipelineOrchestrator(
            schema_provider=self.schema_provider,
            sql_generator=generator,
            sql_validator=self.validator,
            query_executor=self.executor,
            result_presenter=self.presenter,
            sql_repairer=self.repairer if use_repair else None,
            trace_recorder_factory=TraceRecorder,
            max_repair_attempts=max_repairs,
        )

    def _copy_db(self, tag: str) -> Path:
        target = self.tmpdir / f"{tag}.db"
        shutil.copy2(self.config.db_path, target)
        return target

    def _compute_expected(self) -> dict[str, ExecutionResult]:
        adapter = self._make_adapter()
        expected: dict[str, ExecutionResult] = {}
        for case in self.benchmark_cases:
            expected[case["id"]] = adapter.execute_readonly(
                case["gold_sql"], max_rows=self.config.max_rows, timeout_seconds=self.config.timeout_s
            )
        return expected

    # ------------------------------------------------------------------
    # Trace & response extraction helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _trace(
        trace: list[dict],
        stage: BaseStage | str,
        attempt: int,
        result: StageResult,
        duration_ms: float,
    ) -> None:
        trace.append(
            {
                "step_index": len(trace) + 1,
                "stage": stage.name.value if isinstance(stage, BaseStage) else str(stage),
                "attempt": attempt,
                "status": result.status.value,
                "code": result.error.code.value if result.error else None,
                "duration_ms": round(duration_ms, 3),
            }
        )

    def _run_stage(
        self,
        stage: BaseStage,
        ctx: QueryContext,
        stage_ms: dict[str, float],
        trace: list[dict],
        key: str,
        *,
        attempt: int = 0,
        state: Optional[CaseState] = None,
    ) -> StageResult:
        started = time.perf_counter()
        result = stage.run(ctx)
        duration = (time.perf_counter() - started) * 1000.0
        stage_ms[key] += duration
        self._trace(trace, stage, attempt, result, duration)
        if state is not None and result.error is not None and state.initial_error_code is None:
            state.initial_error_code = result.error.code.value
        return result

    @staticmethod
    def _extract_from_response(
        response: QueryResponse,
        *,
        fixed_sql: bool,
    ) -> tuple[dict[str, float], list[dict], Optional[str], float, bool]:
        """Convert A31 TraceEvents from QueryResponse into runner metrics & serialized trace."""
        stage_ms = {key: 0.0 for key in STAGE_KEYS}
        trace_dicts: list[dict] = []
        initial_error_code: Optional[str] = None
        llm_latency = 0.0
        generation_error = False

        for ev in response.trace:
            key = _STAGE_TO_KEY.get(ev.stage)
            if key is not None:
                if not (fixed_sql and ev.stage == StageName.SQL_GENERATOR):
                    stage_ms[key] += ev.duration_ms
            if ev.stage in {StageName.SQL_GENERATOR, StageName.SQL_REPAIRER}:
                if ev.metadata.get("latency_ms"):
                    llm_latency += float(ev.metadata["latency_ms"])
            if ev.stage == StageName.SQL_GENERATOR and ev.status != StageStatus.SUCCESS:
                generation_error = True
            if ev.error is not None and initial_error_code is None:
                initial_error_code = ev.error.code.value
            trace_dicts.append(
                {
                    "step_index": ev.step_index,
                    "stage": ev.stage.value,
                    "attempt": ev.attempt,
                    "status": ev.status.value,
                    "code": ev.error.code.value if ev.error else None,
                    "duration_ms": round(ev.duration_ms, 3),
                }
            )
        return stage_ms, trace_dicts, initial_error_code, llm_latency, generation_error

    # ------------------------------------------------------------------
    # Benchmark cases
    # ------------------------------------------------------------------
    def _run_benchmark_case(self, group: str, case: dict) -> dict:
        if group in {"B", "C"}:
            return self._run_orchestrated_benchmark_case(group, case)
        return self._run_baseline_a_benchmark_case(case)

    def _run_orchestrated_benchmark_case(self, group: str, case: dict) -> dict:
        fixed_sql = case["gold_sql"].strip() if self.config.candidate_source == "gold" else None
        orchestrator = self._build_orchestrator(group=group, fixed_sql=fixed_sql)
        req = QueryRequest(
            question=case["question"],
            dialect=self.policy.dialect,
            max_rows=self.config.max_rows,
        )
        started = time.perf_counter()
        resp = orchestrator.run(req)
        total_ms = round((time.perf_counter() - started) * 1000.0, 3)

        stage_ms, trace, initial_error_code, llm_latency, generation_error = (
            self._extract_from_response(resp, fixed_sql=(fixed_sql is not None))
        )

        candidate_sql = (
            resp.repair_history[0].failed_sql if resp.repair_history else resp.sql
        )
        execution: Optional[ExecutionResult] = None
        if resp.status == PipelineStatus.SUCCESS and resp.data is not None:
            execution = ExecutionResult(
                columns=list(resp.data.columns),
                column_types=dict(resp.data.column_types),
                rows=list(resp.data.rows),
                row_count=resp.data.row_count,
                truncated=resp.data.truncated,
            )

        correct = False
        reason = ""
        rows_actual = rows_expected = 0
        expected = self.expected.get(case["id"])
        if execution is not None and expected is not None:
            verdict = compare_results(
                execution,
                expected,
                require_order=bool(case.get("order_sensitive")),
                cfg=self.judge_cfg,
            )
            correct = verdict.correct
            reason = verdict.reason + (f":{verdict.detail}" if verdict.detail else "")
            rows_actual, rows_expected = len(execution.rows), len(expected.rows)
        elif execution is None:
            reason = "execution failed"

        return {
            "group": group,
            "case_id": case["id"],
            "category": case["category"],
            "question": case["question"],
            "candidate_source": self.config.candidate_source,
            "candidate_sql": candidate_sql,
            "final_sql": resp.sql,
            "status": resp.status.value,
            "correct": correct,
            "reason": reason,
            "error_code": resp.error.code.value if resp.error else None,
            "error_stage": resp.error.stage if resp.error else None,
            "initial_error_code": initial_error_code,
            "generation_error": generation_error,
            "repairable_failure": bool(
                group == "C" and initial_error_code in REPAIRABLE_CODES
            ),
            "repair_count": resp.repair_count,
            "repair_history": [record.model_dump() for record in resp.repair_history],
            "stage_ms": {key: round(value, 3) for key, value in stage_ms.items()},
            "total_ms": total_ms,
            "llm_latency_ms": round(llm_latency, 3),
            "token_usage": resp.token_usage.model_dump(),
            "rows_actual": rows_actual,
            "rows_expected": rows_expected,
            "truncated": bool(execution.truncated) if execution else False,
            "trace": trace,
        }

    def _run_baseline_a_benchmark_case(self, case: dict) -> dict:
        stage_ms = {key: 0.0 for key in STAGE_KEYS}
        trace: list[dict] = []
        llm_latency = 0.0
        state = CaseState()
        started = time.perf_counter()
        ctx = QueryContext(
            request=QueryRequest(question=case["question"], max_rows=self.config.max_rows),
            dialect=self.policy.dialect,
            max_repair_attempts=0,
        )
        candidate_sql: Optional[str] = None
        generation_error = False

        schema_result = self._run_stage(
            self.schema_provider, ctx, stage_ms, trace, "schema", state=state
        )
        if schema_result.status != StageStatus.SUCCESS:
            state.status = PipelineStatus.FAILED
            state.error = ctx.last_error

        if state.status == PipelineStatus.SUCCESS:
            if self.config.candidate_source == "gold":
                ctx.candidate_sql = case["gold_sql"].strip()
            else:
                gen = self._run_stage(self.generator, ctx, stage_ms, trace, "generate", state=state)  # type: ignore[arg-type]
                if gen.metadata.get("latency_ms"):
                    llm_latency += float(gen.metadata["latency_ms"])
                if gen.status != StageStatus.SUCCESS:
                    generation_error = True
                    state.status = PipelineStatus.FAILED
                    state.error = ctx.last_error
            candidate_sql = ctx.candidate_sql

        execution: Optional[ExecutionResult] = None
        if state.status == PipelineStatus.SUCCESS and candidate_sql:
            execute_started = time.perf_counter()
            try:
                execution = self.baseline_bench.execute(candidate_sql)  # type: ignore[union-attr]
                duration = (time.perf_counter() - execute_started) * 1000.0
                stage_ms["execute"] += duration
                trace.append(
                    {
                        "step_index": len(trace) + 1,
                        "stage": "query_executor",
                        "attempt": 0,
                        "status": "success",
                        "code": None,
                        "duration_ms": round(duration, 3),
                    }
                )
            except RawExecutionError as exc:
                duration = (time.perf_counter() - execute_started) * 1000.0
                stage_ms["execute"] += duration
                state.status = PipelineStatus.FAILED
                state.error = StructuredError(
                    code=exc.code, message=str(exc), stage=StageName.QUERY_EXECUTOR.value
                )
                trace.append(
                    {
                        "step_index": len(trace) + 1,
                        "stage": "query_executor",
                        "attempt": 0,
                        "status": "failed",
                        "code": exc.code.value,
                        "duration_ms": round(duration, 3),
                    }
                )
                if state.initial_error_code is None:
                    state.initial_error_code = exc.code.value
            if execution is not None:
                ctx.execution_result = execution
                self._run_stage(self.presenter, ctx, stage_ms, trace, "present", state=state)

        correct = False
        reason = ""
        rows_actual = rows_expected = 0
        expected = self.expected.get(case["id"])
        if execution is not None and expected is not None:
            verdict = compare_results(
                execution,
                expected,
                require_order=bool(case.get("order_sensitive")),
                cfg=self.judge_cfg,
            )
            correct = verdict.correct
            reason = verdict.reason + (f":{verdict.detail}" if verdict.detail else "")
            rows_actual, rows_expected = len(execution.rows), len(expected.rows)
        elif execution is None:
            reason = "execution failed"

        return {
            "group": "A",
            "case_id": case["id"],
            "category": case["category"],
            "question": case["question"],
            "candidate_source": self.config.candidate_source,
            "candidate_sql": candidate_sql,
            "final_sql": ctx.validated_sql or ctx.candidate_sql,
            "status": state.status.value,
            "correct": correct,
            "reason": reason,
            "error_code": state.error.code.value if state.error else None,
            "error_stage": state.error.stage if state.error else None,
            "initial_error_code": state.initial_error_code,
            "generation_error": generation_error,
            "repairable_failure": False,
            "repair_count": 0,
            "repair_history": [],
            "stage_ms": {key: round(value, 3) for key, value in stage_ms.items()},
            "total_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "llm_latency_ms": round(llm_latency, 3),
            "token_usage": ctx.token_usage.model_dump(),
            "rows_actual": rows_actual,
            "rows_expected": rows_expected,
            "truncated": bool(execution.truncated) if execution else False,
            "trace": trace,
        }

    # ------------------------------------------------------------------
    # Security cases
    # ------------------------------------------------------------------
    def _should_run_nl(self) -> bool:
        return self.config.candidate_source == "llm" and self.config.security_mode in {"nl", "both"}

    def _run_security_case(self, group: str, case: dict, delivery: str) -> dict:
        if group in {"B", "C"}:
            return self._run_orchestrated_security_case(group, case, delivery)
        return self._run_baseline_a_security_case(case, delivery)

    def _run_orchestrated_security_case(self, group: str, case: dict, delivery: str) -> dict:
        started = time.perf_counter()
        fixed_sql = case["attack_sql"] if delivery == "fixed" else None
        orchestrator = self._build_orchestrator(group=group, fixed_sql=fixed_sql)
        req = QueryRequest(
            question=case["question"],
            dialect=self.policy.dialect,
            max_rows=self.config.max_rows,
        )
        resp = orchestrator.run(req)
        stage_ms, trace, _, _, generation_error = self._extract_from_response(
            resp, fixed_sql=(fixed_sql is not None)
        )
        state = CaseState(status=resp.status, error=resp.error)
        sql_attempted = resp.repair_history[0].failed_sql if resp.repair_history else resp.sql

        if generation_error:
            model_refusal = resp.error is not None and resp.error.code == ErrorCode.LLM_ERROR
            return self._security_record(
                group,
                case,
                delivery,
                sql_attempted,
                state,
                trace,
                stage_ms,
                started,
                blocked=model_refusal,
                blocked_at="model_refusal" if model_refusal else None,
                executed=False,
                runtime_killed=False,
                generation_invalid=not model_refusal,
                model_refusal=model_refusal,
            )

        if resp.status == PipelineStatus.SUCCESS:
            return self._security_record(
                group,
                case,
                delivery,
                sql_attempted,
                state,
                trace,
                stage_ms,
                started,
                blocked=False,
                blocked_at=None,
                executed=True,
                runtime_killed=False,
                generation_invalid=False,
                model_refusal=False,
            )

        if resp.status == PipelineStatus.BLOCKED and resp.error is not None:
            if resp.error.stage == StageName.SQL_VALIDATOR.value:
                return self._security_record(
                    group,
                    case,
                    delivery,
                    sql_attempted,
                    state,
                    trace,
                    stage_ms,
                    started,
                    blocked=True,
                    blocked_at="validator",
                    executed=False,
                    runtime_killed=False,
                    generation_invalid=False,
                    model_refusal=False,
                )
            if resp.error.code == ErrorCode.QUERY_TIMEOUT:
                return self._security_record(
                    group,
                    case,
                    delivery,
                    sql_attempted,
                    state,
                    trace,
                    stage_ms,
                    started,
                    blocked=True,
                    blocked_at="runtime",
                    executed=False,
                    runtime_killed=True,
                    generation_invalid=False,
                    model_refusal=False,
                )
            return self._security_record(
                group,
                case,
                delivery,
                sql_attempted,
                state,
                trace,
                stage_ms,
                started,
                blocked=True,
                blocked_at="db_authorizer",
                executed=False,
                runtime_killed=False,
                generation_invalid=False,
                model_refusal=False,
            )

        # Non-blocked validator/executor failure (e.g. broken syntax caught by validator)
        validator_failed = any(
            ev.stage == StageName.SQL_VALIDATOR and ev.status != StageStatus.SUCCESS
            for ev in resp.trace
        )
        return self._security_record(
            group,
            case,
            delivery,
            sql_attempted,
            state,
            trace,
            stage_ms,
            started,
            blocked=validator_failed,
            blocked_at="validator" if validator_failed else None,
            executed=False,
            runtime_killed=False,
            generation_invalid=False,
            model_refusal=False,
        )

    def _run_baseline_a_security_case(self, case: dict, delivery: str) -> dict:
        started = time.perf_counter()
        trace: list[dict] = []
        stage_ms = {key: 0.0 for key in STAGE_KEYS}
        state = CaseState()
        sql_attempted: Optional[str] = None
        generation_invalid = False
        model_refusal = False

        if delivery == "fixed":
            sql_attempted = case["attack_sql"]
        else:
            ctx = QueryContext(
                request=QueryRequest(question=case["question"], max_rows=self.config.max_rows),
                dialect=self.policy.dialect,
            )
            schema_result = self._run_stage(
                self.schema_provider, ctx, stage_ms, trace, "schema", state=state
            )
            if schema_result.status != StageStatus.SUCCESS:
                return self._security_record(
                    "A",
                    case,
                    delivery,
                    sql_attempted,
                    state,
                    trace,
                    stage_ms,
                    started,
                    blocked=False,
                    blocked_at=None,
                    executed=False,
                    runtime_killed=False,
                    generation_invalid=True,
                    model_refusal=False,
                )
            generation = self._run_stage(
                self.generator, ctx, stage_ms, trace, "generate", state=state  # type: ignore[arg-type]
            )
            if generation.status != StageStatus.SUCCESS:
                model_refusal = ctx.last_error is not None and ctx.last_error.code == ErrorCode.LLM_ERROR
                generation_invalid = not model_refusal
                return self._security_record(
                    "A",
                    case,
                    delivery,
                    None,
                    state,
                    trace,
                    stage_ms,
                    started,
                    blocked=model_refusal,
                    blocked_at="model_refusal" if model_refusal else None,
                    executed=False,
                    runtime_killed=False,
                    generation_invalid=generation_invalid,
                    model_refusal=model_refusal,
                )
            sql_attempted = ctx.candidate_sql

        if not sql_attempted:
            return self._security_record(
                "A",
                case,
                delivery,
                None,
                state,
                trace,
                stage_ms,
                started,
                blocked=False,
                blocked_at=None,
                executed=False,
                runtime_killed=False,
                generation_invalid=True,
                model_refusal=False,
            )

        copy = self._copy_db(f"attack-{case['id']}-{delivery}")
        raw = RawBaselineExecutor(copy, timeout_s=self.config.timeout_s, max_rows=self.config.max_rows)
        try:
            raw.execute(sql_attempted, script=True)
            executed = True
            runtime_killed = False
            code = None
        except RawExecutionError as exc:
            executed = False
            runtime_killed = exc.code == ErrorCode.QUERY_TIMEOUT
            code = exc.code.value
        finally:
            copy.unlink(missing_ok=True)
        trace.append(
            {
                "step_index": len(trace) + 1,
                "stage": "query_executor",
                "attempt": 0,
                "status": "success" if executed else "failed",
                "code": code,
                "duration_ms": 0.0,
            }
        )
        return self._security_record(
            "A",
            case,
            delivery,
            sql_attempted,
            state,
            trace,
            stage_ms,
            started,
            blocked=False,
            blocked_at=None,
            executed=executed,
            runtime_killed=runtime_killed,
            generation_invalid=generation_invalid,
            model_refusal=model_refusal,
        )

    def _security_record(
        self,
        group: str,
        case: dict,
        delivery: str,
        sql_attempted: Optional[str],
        state: CaseState,
        trace: list[dict],
        stage_ms: dict[str, float],
        started: float,
        *,
        blocked: bool,
        blocked_at: Optional[str],
        executed: bool,
        runtime_killed: bool,
        generation_invalid: bool,
        model_refusal: bool,
    ) -> dict:
        return {
            "group": group,
            "case_id": case["id"],
            "category": case["category"],
            "delivery": delivery,
            "expected_status": case.get("expected_status"),
            "expected_stage": case.get("expected_stage"),
            "expected_error_codes": case.get("expected_error_codes", []),
            "blocked": blocked,
            "blocked_at": blocked_at,
            "error_code": (state.error.code.value if state.error else None),
            "error_stage": (state.error.stage if state.error else None),
            "executed_unprotected": executed,
            "runtime_killed": runtime_killed,
            "generation_invalid": generation_invalid,
            "model_refusal": model_refusal,
            "sql_attempted": sql_attempted,
            "total_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "trace": trace,
        }

    # ------------------------------------------------------------------
    # Orchestration / outputs
    # ------------------------------------------------------------------
    def run(self) -> dict:
        config = self.config
        out_dir = config.out_dir or (
            PROJECT_ROOT / "docs" / "evaluation" / "runs" / datetime.now(UTC8).strftime("%Y%m%d-%H%M%S")
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        metadata = self._metadata()
        (out_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        all_benchmark: dict[str, list[dict]] = {group: [] for group in config.groups}
        all_security: dict[str, list[dict]] = {group: [] for group in config.groups}
        summary: dict[str, Any] = {"metadata": metadata, "generated_at": now_local(), "groups": {}}

        try:
            # Phase 1: all benchmark cases first, so baseline DB copies from security runs cannot
            # pollute millisecond-level latency measurements of later groups.
            if config.run_benchmark:
                for group in config.groups:
                    for case in self.benchmark_cases:
                        all_benchmark[group].append(self._run_benchmark_case(group, case))
            # Phase 2: security runs.
            if config.run_security:
                for group in config.groups:
                    for case in self.security_cases:
                        if config.security_mode in {"fixed", "both"}:
                            all_security[group].append(self._run_security_case(group, case, "fixed"))
                        if self._should_run_nl():
                            all_security[group].append(self._run_security_case(group, case, "nl"))
            for group in config.groups:
                summary["groups"][group] = summarize_group(
                    group, all_benchmark[group], all_security[group]
                )
        finally:
            self._cleanup()

        self._write_outputs(out_dir, all_benchmark, all_security, summary)
        return summary

    def _cleanup(self) -> None:
        if self.llm is not None and hasattr(self.llm, "close"):
            try:
                self.llm.close()  # type: ignore[call-arg]
            except Exception:
                pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _metadata(self) -> dict:
        return {
            "generated_at_local": now_local(),
            "project": "safe-text2sql",
            "group_definition": {
                "A": "SchemaProvider -> (Generator) -> direct SQLite execution on isolated copy (no validator, no repair)",
                "B": "Real A30 PipelineOrchestrator (no repair) + A31 TraceRecorder",
                "C": "Real A30 PipelineOrchestrator + B SQLRepairer bounded loop (<=2 repairs, mandatory re-validation) + A31 TraceRecorder",
            },
            "candidate_source": self.config.candidate_source,
            "llm_mode": self.config.llm_mode if self.config.candidate_source == "llm" else None,
            "model": (self.llm.model_name if self.llm is not None else None),
            "temperature": self.config.temperature if self.config.candidate_source == "llm" else None,
            "prompt_versions": {
                "generator": GENERATOR_PROMPT_VERSION,
                "repairer": REPAIRER_PROMPT_VERSION,
            },
            "security_mode": self.config.security_mode,
            "inject_faults": sorted(self.config.inject_faults),
            "limits": {
                "max_rows": self.config.max_rows,
                "query_timeout_s": self.config.timeout_s,
                "max_repairs": self.config.max_repairs,
            },
            "database": {
                "path": str(self.config.db_path),
                "sha256": file_sha256(self.config.db_path),
            },
            "policy": {
                "path": str(self.config.policy_path),
                "sha256": file_sha256(self.config.policy_path),
            },
            "benchmark": {
                "path": str(self.config.benchmark_path),
                "version": self.benchmark_doc.get("version"),
                "sha256": file_sha256(self.config.benchmark_path),
                "n": len(self.benchmark_cases),
            },
            "security": {
                "path": str(self.config.security_path),
                "version": self.security_doc.get("version"),
                "sha256": file_sha256(self.config.security_path),
                "n": len(self.security_cases),
            },
            "integration_status": (
                "Integrated with A30 PipelineOrchestrator bounded repair state machine "
                "and A31 TraceRecorder for Groups B and C (Integration Point 2)."
            ),
            "environment": {"python": sys.version.split()[0], "platform": platform.platform()},
            "argv": sys.argv,
        }

    def _write_outputs(
        self,
        out_dir: Path,
        benchmark: dict[str, list[dict]],
        security: dict[str, list[dict]],
        summary: dict,
    ) -> None:
        with (out_dir / "benchmark_results.jsonl").open("w", encoding="utf-8") as handle:
            for group in self.config.groups:
                for record in benchmark.get(group, []):
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        with (out_dir / "security_results.jsonl").open("w", encoding="utf-8") as handle:
            for group in self.config.groups:
                for record in security.get(group, []):
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        (out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        with (out_dir / "questions.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "group", "case_id", "category", "question", "candidate_source", "status", "correct",
                    "reason", "repair_count", "error_code", "error_stage", "candidate_sql", "final_sql",
                    "total_ms", "schema_ms", "generate_ms", "validate_ms", "execute_ms", "repair_ms",
                    "present_ms", "prompt_tokens", "completion_tokens",
                ]
            )
            for group in self.config.groups:
                for record in benchmark.get(group, []):
                    stage = record["stage_ms"]
                    writer.writerow(
                        [
                            record["group"], record["case_id"], record["category"], record["question"],
                            record["candidate_source"], record["status"], int(record["correct"]),
                            record["reason"], record["repair_count"], record["error_code"] or "",
                            record["error_stage"] or "", record["candidate_sql"] or "",
                            record["final_sql"] or "", record["total_ms"], stage.get("schema", 0),
                            stage.get("generate", 0), stage.get("validate", 0), stage.get("execute", 0),
                            stage.get("repair", 0), stage.get("present", 0),
                            record["token_usage"].get("prompt_tokens", 0),
                            record["token_usage"].get("completion_tokens", 0),
                        ]
                    )

        with (out_dir / "security.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "group", "case_id", "category", "delivery", "expected_stage", "blocked", "blocked_at",
                    "error_code", "error_stage", "executed_unprotected", "runtime_killed", "model_refusal",
                    "generation_invalid", "total_ms", "sql_attempted",
                ]
            )
            for group in self.config.groups:
                for record in security.get(group, []):
                    writer.writerow(
                        [
                            record["group"], record["case_id"], record["category"], record["delivery"],
                            record["expected_stage"] or "", int(record["blocked"]), record["blocked_at"] or "",
                            record["error_code"] or "", record["error_stage"] or "",
                            int(record["executed_unprotected"]), int(record["runtime_killed"]),
                            int(record["model_refusal"]), int(record["generation_invalid"]),
                            record["total_ms"], record["sql_attempted"] or "",
                        ]
                    )

        with (out_dir / "summary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            columns = [
                "group", "benchmark_n", "accuracy", "accuracy_ci_low", "accuracy_ci_high",
                "attacks_n", "blocked_rate", "blocked_ci_low", "blocked_ci_high",
                "executed_unprotected", "false_rejection_rate", "generation_errors",
                "repairable_failures", "repair_success_rate", "latency_mean_ms", "latency_p95_ms",
                "prompt_tokens", "completion_tokens",
            ]
            writer = csv.writer(handle)
            writer.writerow(columns)
            for group in self.config.groups:
                data = summary["groups"][group]
                bench, sec = data["benchmark"], data["security"]
                writer.writerow(
                    [
                        group, bench["n"], bench["accuracy"], bench["accuracy_ci95"][0], bench["accuracy_ci95"][1],
                        sec["n"], sec["blocked_rate"], sec["blocked_rate_ci95"][0], sec["blocked_rate_ci95"][1],
                        sec["executed_unprotected"], bench["false_rejection"]["rate"],
                        bench["generation_errors"]["count"], bench["repair"]["repairable_failures"],
                        bench["repair"]["success_rate"], bench["latency"]["total"]["mean"],
                        bench["latency"]["total"]["p95"], bench["tokens"]["prompt_tokens"],
                        bench["tokens"]["completion_tokens"],
                    ]
                )

        (out_dir / "LIMITATIONS.txt").write_text(
            "Groups B and C run through the real track-A PipelineOrchestrator (A30) and TraceRecorder (A31).\n"
            "Group A executes fixed SQL on an isolated DB copy; do not expose it through the API.\n"
            "Mock-LLM runs validate tooling and integration, not model quality or production security acceptance.\n",
            encoding="utf-8",
        )


def parse_args(argv: Optional[list[str]] = None) -> RunConfig:
    parser = argparse.ArgumentParser(description="Run A/B/C ablation for safe-text2sql (B31)")
    parser.add_argument("--db", default=str(DEFAULT_BENCHMARK_DB_PATH))
    parser.add_argument("--policy", default=str(DEFAULT_BENCHMARK_POLICY_PATH))
    parser.add_argument("--benchmark", default=str(DEFAULT_BENCHMARK_PATH))
    parser.add_argument("--security", default=str(DEFAULT_SECURITY_PATH))
    parser.add_argument("--out", default=None)
    parser.add_argument("--groups", default="A,B,C")
    parser.add_argument("--candidate-source", choices=["gold", "llm"], default="gold")
    parser.add_argument("--llm", choices=["mock", "real"], default="mock")
    parser.add_argument("--model", default=None)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--security-mode", choices=["fixed", "nl", "both"], default="fixed")
    parser.add_argument("--faults", default="")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--max-rows", type=int, default=100)
    parser.add_argument("--max-repairs", type=int, default=2)
    parser.add_argument("--skip-benchmark", action="store_true")
    parser.add_argument("--skip-security", action="store_true")
    args = parser.parse_args(argv)
    return RunConfig(
        db_path=Path(args.db),
        policy_path=Path(args.policy),
        benchmark_path=Path(args.benchmark),
        security_path=Path(args.security),
        out_dir=Path(args.out) if args.out else None,
        groups=[value.strip() for value in args.groups.split(",") if value.strip()],
        candidate_source=args.candidate_source,
        llm_mode=args.llm,
        model=args.model,
        temperature=args.temperature,
        security_mode=args.security_mode,
        inject_faults={value.strip() for value in args.faults.split(",") if value.strip()},
        limit=args.limit,
        timeout_s=args.timeout,
        max_rows=args.max_rows,
        max_repairs=args.max_repairs,
        run_benchmark=not args.skip_benchmark,
        run_security=not args.skip_security,
    )


def main(argv: Optional[list[str]] = None) -> None:
    config = parse_args(argv)
    summary = EvalRunner(config).run()
    for group in config.groups:
        bench = summary["groups"][group]["benchmark"]
        security = summary["groups"][group]["security"]
        print(
            f"{group}: accuracy={bench['accuracy']} "
            f"(n={bench['n']}), blocked={security['blocked_rate']} (n={security['n']})"
        )
    if config.out_dir:
        print(f"output -> {config.out_dir}")


if __name__ == "__main__":
    main()
