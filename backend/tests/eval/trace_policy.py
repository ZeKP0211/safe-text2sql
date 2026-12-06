"""Trace-driven cost-sensitive action policy for Text-to-SQL (B-track innovation).

Pipeline:
1. `collect`: run BIRD questions through a weak model (initial + probe), execute real
   Validator/Executor, record A31 TraceRecorder events, and evaluate four actions:
   accept / repair / resample / escalate.
2. `train`: group-by-db cross-validation; train one cost-sensitive utility regressor per
   action from trace features; compare with weak/strong/fixed baselines and the oracle.
3. `report`: write JSON/Markdown with accuracy, cost, cost per correct and action mix.

Labels never enter the policy features. The observation is intentionally post-hoc:
Validator/Executor error codes, stage durations and initial/probe execution agreement.
This complements pre-hoc complexity routing (EllieSQL) with cheap SQL-native verification.

Usage:
    python -m backend.tests.eval.trace_policy collect --dataset bird --bird-dir data/bird \
        --per-db 8 --llm real --weak-model deepseek-v4.1-flash-1017 \
        --strong-model qwen4-max --schema-linking \
        --out docs/evaluation/policy/bird_traces.jsonl
    python -m backend.tests.eval.trace_policy train \
        --data docs/evaluation/policy/bird_traces.jsonl \
        --out docs/evaluation/policy
"""

from __future__ import annotations

import argparse
import json
import pickle
import re
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any, Optional

import sqlglot

from backend.contracts import StageName, StageStatus
from backend.observability import TraceRecorder
from backend.tests.eval.adaptive_runner import (
    CaseRuntime,
    DBRuntime,
    Tier,
    build_tiers,
    contract_violations,
    is_complex_question,
)
from backend.tests.eval.cases import EvalCase, load_bird_cases, load_ecommerce_cases
from backend.tests.eval.judge import compare_results
from backend.tests.eval.metrics import wilson_interval
from data.benchmark_db.init_benchmark_db import DEFAULT_BENCHMARK_DB_PATH, DEFAULT_BENCHMARK_POLICY_PATH

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ECOMMERCE_BENCHMARK = Path(__file__).with_name("benchmark.json")
DEFAULT_DATA = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_traces.jsonl"
DEFAULT_OUT = PROJECT_ROOT / "docs" / "evaluation" / "policy"

ACTIONS = ("accept", "repair", "resample", "escalate")
_SECURITY_OR_LIMIT = {"NON_SELECT_STATEMENT", "MULTI_STATEMENT_INJECTION", "FORBIDDEN_TABLE_ACCESS",
                      "FORBIDDEN_COLUMN_ACCESS", "SYSTEM_CATALOG_ACCESS", "DANGEROUS_SQL_SYNTAX",
                      "AUTHORIZER_DENIED", "QUERY_TIMEOUT"}


@dataclass
class Attempt:
    sql: Optional[str] = None
    valid: bool = False
    correct: bool = False
    error_code: Optional[str] = None
    error_stage: Optional[str] = None
    signature: Optional[tuple] = None
    weak_tokens: int = 0
    strong_tokens: int = 0
    model_ms: float = 0.0
    tool_ms: float = 0.0
    events: list[dict] = field(default_factory=list)
    result: Any = None


def _tokens_delta(before, after) -> tuple[int, int]:
    prompt = max(0, after.prompt_tokens - before.prompt_tokens)
    completion = max(0, after.completion_tokens - before.completion_tokens)
    return prompt, completion


def _event_dict(event) -> dict:
    return event.model_dump(mode="json")


class TraceCollector:
    def __init__(
        self,
        *,
        schema_linking: bool,
        top_k: int,
        max_rows: int,
        timeout_s: float,
        strong_price_ratio: float = 10.0,
    ) -> None:
        self.schema_linking = schema_linking
        self.top_k = top_k
        self.max_rows = max_rows
        self.timeout_s = timeout_s
        self.strong_price_ratio = max(1.0, strong_price_ratio)
        self._db_cache: dict[str, DBRuntime] = {}

    def _db(self, case: EvalCase) -> DBRuntime:
        key = str(case.db_path)
        if key not in self._db_cache:
            self._db_cache[key] = DBRuntime(case, max_rows=self.max_rows, timeout_s=self.timeout_s)
        return self._db_cache[key]

    def _case_runtime(self, case: EvalCase) -> CaseRuntime:
        return CaseRuntime(
            case,
            self._db(case),
            schema_linking=self.schema_linking,
            top_k=self.top_k,
        )

    def _stage(self, recorder: TraceRecorder, stage, context, *, attempt: int = 0):
        handle = recorder.start_stage(
            context.trace_id,
            stage.name,
            attempt=attempt,
            input_summary=(context.candidate_sql or context.request.question)[:200],
        )
        result = stage.run(context)
        recorder.end_stage(
            handle,
            status=result.status,
            output_summary=result.output_summary,
            error=result.error,
            metadata=result.metadata,
        )
        return result

    def _verify(self, runtime: CaseRuntime, context, recorder: TraceRecorder, *, attempt: int = 0) -> Attempt:
        validation = self._stage(recorder, runtime.db.validator, context, attempt=attempt)
        execution = None
        if validation.status == StageStatus.SUCCESS:
            execution = self._stage(recorder, runtime.db.executor, context, attempt=attempt)
        if execution is not None and execution.status == StageStatus.SUCCESS:
            self._stage(recorder, runtime.db.presenter, context, attempt=attempt)
        events = [_event_dict(event) for event in recorder.get_events()]
        signature = None
        valid = execution is not None and execution.status == StageStatus.SUCCESS
        correct = False
        error = context.last_error
        if valid and context.execution_result is not None:
            signature = runtime._signature(context.execution_result)  # type: ignore[attr-defined]
            verdict = compare_results(
                context.execution_result,
                runtime._expected,  # type: ignore[attr-defined]
                require_order=runtime.case.order_sensitive,
                cfg=runtime.judge,  # type: ignore[attr-defined]
            )
            correct = verdict.correct
        return Attempt(
            sql=context.candidate_sql,
            valid=valid,
            correct=correct,
            error_code=error.code.value if error else None,
            error_stage=error.stage if error else None,
            signature=signature,
            tool_ms=sum(float(event.get("duration_ms", 0.0)) for event in events),
            events=events,
            result=context.execution_result,
        )

    def _generate(
        self,
        tier: Tier,
        runtime: CaseRuntime,
        *,
        sample: bool,
        recorder: TraceRecorder,
        context=None,
    ) -> Attempt:
        context = context or runtime.new_context()
        before = context.token_usage
        stage = tier.generator_sample if sample else tier.generator
        handle = recorder.start_stage(
            context.trace_id,
            StageName.SQL_GENERATOR,
            attempt=0,
            input_summary=context.request.question[:200],
        )
        result = stage.run(context)
        recorder.end_stage(
            handle,
            status=result.status,
            output_summary=result.output_summary,
            error=result.error,
            metadata=result.metadata,
        )
        prompt, completion = _tokens_delta(before, context.token_usage)
        attempt = self._verify(runtime, context, recorder, attempt=0)
        attempt.model_ms += float(result.metadata.get("latency_ms", 0.0))
        if tier.label == "weak":
            attempt.weak_tokens += prompt + completion
        else:
            attempt.strong_tokens += prompt + completion
        return attempt

    def _repair(
        self,
        tier: Tier,
        runtime: CaseRuntime,
        initial: Attempt,
        initial_context,
    ) -> Attempt:
        recorder = TraceRecorder()
        before = initial_context.token_usage
        handle = recorder.start_stage(
            initial_context.trace_id,
            StageName.SQL_REPAIRER,
            attempt=1,
            input_summary=(initial.sql or "")[:200],
        )
        result = tier.repairer.run(initial_context)
        recorder.end_stage(
            handle,
            status=result.status,
            output_summary=result.output_summary,
            error=result.error,
            metadata=result.metadata,
        )
        prompt, completion = _tokens_delta(before, initial_context.token_usage)
        if result.status != StageStatus.SUCCESS:
            return Attempt(error_code=result.error.code.value if result.error else None,
                           error_stage=result.error.stage if result.error else None,
                           weak_tokens=prompt + completion,
                           model_ms=float(result.metadata.get("latency_ms", 0.0)),
                           events=[_event_dict(event) for event in recorder.get_events()])
        repaired = self._verify(runtime, initial_context, recorder, attempt=1)
        repaired.model_ms += float(result.metadata.get("latency_ms", 0.0))
        repaired.weak_tokens += prompt + completion
        return repaired

    def collect_case(self, case: EvalCase, tiers: dict[str, Tier]) -> dict[str, Any]:
        runtime = self._case_runtime(case)
        weak = tiers["weak"]
        strong = tiers["strong"]
        recorder = TraceRecorder()

        initial_context = runtime.new_context()
        initial = self._generate(weak, runtime, sample=False, recorder=recorder, context=initial_context)
        initial_cost = initial.weak_tokens
        initial_trace = initial.events

        # Cheap probe for execution agreement (adds one weak call to the observation).
        probe: Optional[Attempt] = None
        probe_cost = 0
        if initial.error_code not in _SECURITY_OR_LIMIT:
            probe_recorder = TraceRecorder()
            probe = self._generate(weak, runtime, sample=True, recorder=probe_recorder)
            probe_cost = probe.weak_tokens

        security = initial.error_code in _SECURITY_OR_LIMIT
        actions: dict[str, dict[str, Any]] = {
            "accept": {"available": True, "correct": initial.correct, "cost": 0},
            "repair": {"available": False},
            "resample": {"available": False},
            "escalate": {"available": False},
        }
        if not security:
            if initial.error_code and initial_context.last_error and initial_context.last_error.is_repairable:
                repaired = self._repair(weak, runtime, initial, initial_context)
                actions["repair"] = {
                    "available": True,
                    "correct": repaired.correct,
                    "cost": repaired.weak_tokens,
                }
            # Collect counterfactual labels for every non-security query; the learned policy
            # decides whether to spend on resampling/escalation.
            if True:
                extra_recorder = TraceRecorder()
                extra = self._generate(weak, runtime, sample=True, recorder=extra_recorder)
                candidates = [initial] + ([probe] if probe is not None else []) + [extra]
                valid = [item for item in candidates if item.valid and item.signature is not None]
                counts: dict[tuple, int] = {}
                for item in valid:
                    counts[item.signature] = counts.get(item.signature, 0) + 1
                chosen = initial
                if counts:
                    best_signature = max(counts, key=counts.get)
                    if counts[best_signature] >= 2:
                        chosen = next(item for item in valid if item.signature == best_signature)
                actions["resample"] = {
                    "available": True,
                    "correct": chosen.correct,
                    "cost": extra.weak_tokens,
                }
                strong_recorder = TraceRecorder()
                escalated = self._generate(strong, runtime, sample=False, recorder=strong_recorder)
                actions["escalate"] = {
                    "available": True,
                    "correct": escalated.correct,
                    "cost": escalated.strong_tokens * self.strong_price_ratio,
                }

        features = self._features(
            case, runtime, initial, probe, initial_trace,
            probe.events if probe is not None else [],
        )
        return {
            "case_id": case.id,
            "db_id": case.policy.database_name,
            "difficulty": case.difficulty,
            "question": case.question,
            "features": features,
            "initial": {
                "sql": initial.sql,
                "valid": initial.valid,
                "correct": initial.correct,
                "error_code": initial.error_code,
                "error_stage": initial.error_stage,
                "tokens": initial_cost,
                "model_ms": round(initial.model_ms, 3),
                "trace": initial_trace,
            },
            "probe": {
                "sql": probe.sql if probe else None,
                "valid": probe.valid if probe else False,
                "correct": probe.correct if probe else False,
                "error_code": probe.error_code if probe else None,
                "tokens": probe_cost,
                "trace": probe.events if probe else [],
            },
            "observation_cost": initial_cost + probe_cost,
            "actions": actions,
        }

    def _features(
        self,
        case: EvalCase,
        runtime: CaseRuntime,
        initial: Attempt,
        probe: Optional[Attempt],
        initial_trace: list[dict],
        probe_trace: list[dict],
    ) -> dict[str, Any]:
        schema = runtime.prompt_schema
        full = runtime.full_schema
        sql_text = initial.sql or ""
        parsed_features = _sql_features(sql_text)
        event_features = _trace_features(initial_trace)
        probe_features = _trace_features(probe_trace)
        agreement = bool(
            probe is not None
            and initial.valid
            and probe.valid
            and initial.signature is not None
            and initial.signature == probe.signature
        )
        result = initial.result
        row_count = len(result.rows) if result is not None else 0
        col_count = len(result.columns) if result is not None else 0
        null_cells = 0
        total_cells = 0
        if result is not None:
            for row in result.rows:
                for column in result.columns:
                    total_cells += 1
                    if row.get(column) is None:
                        null_cells += 1
        return {
            "question_chars": len(case.question),
            "question_words": len(case.question.split()),
            "is_complex": int(is_complex_question(case)),
            "schema_tables": len(schema.tables),
            "schema_columns": sum(len(table.columns) for table in schema.tables),
            "schema_fks": sum(len(table.foreign_keys) for table in schema.tables),
            "full_tables": len(full.tables),
            "initial_valid": int(initial.valid),
            "initial_correct": int(initial.correct),  # label column; excluded from X by name
            "initial_error": initial.error_code or "NONE",
            "initial_error_stage": initial.error_stage or "NONE",
            "initial_tokens": initial.weak_tokens,
            "initial_model_ms": round(initial.model_ms, 3),
            "initial_tool_ms": round(initial.tool_ms, 3),
            "probe_valid": int(probe.valid) if probe else 0,
            "probe_error": (probe.error_code if probe and probe.error_code else "NONE"),
            "agreement": int(agreement),
            "probe_differs": int(bool(probe is not None and initial.valid and probe.valid and not agreement)),
            "row_count": row_count,
            "col_count": col_count,
            "truncated": int(bool(result.truncated)) if result is not None else 0,
            "null_ratio": round(null_cells / total_cells, 4) if total_cells else 0.0,
            "contract_violations": len(contract_violations(case.question, sql_text)),
            **parsed_features,
            **{f"initial_{key}": value for key, value in event_features.items()},
            **{f"probe_{key}": value for key, value in probe_features.items()},
        }


def _sql_features(sql: str) -> dict[str, Any]:
    if not sql:
        return {
            "sql_tables": 0, "sql_joins": 0, "sql_group_by": 0, "sql_order_by": 0,
            "sql_limit": 0, "sql_subqueries": 0, "sql_aggregates": 0, "sql_select_exprs": 0,
            "sql_star": 0,
        }
    try:
        root = sqlglot.parse_one(sql, read="sqlite")
    except Exception:
        return {
            "sql_tables": -1, "sql_joins": 0, "sql_group_by": 0, "sql_order_by": 0,
            "sql_limit": 0, "sql_subqueries": 0, "sql_aggregates": 0, "sql_select_exprs": 0,
            "sql_star": 0,
        }
    tables = set()
    joins = 0
    group_by = 0
    order_by = 0
    limit = 0
    subqueries = 0
    aggregates = 0
    star = 0
    for node in root.walk():
        name = type(node).__name__.lower()
        if name == "table":
            table_name = getattr(node, "name", None)
            if table_name:
                tables.add(str(table_name).lower())
        elif name == "join":
            joins += 1
        elif name == "group":
            group_by += 1
        elif name == "order":
            order_by += 1
        elif name == "limit":
            limit += 1
        elif name in {"subquery", "select"} and node is not root:
            subqueries += 1
        elif name in {"count", "sum", "avg", "min", "max"}:
            aggregates += 1
        elif name == "star":
            star += 1
    select_exprs = len(root.expressions) if hasattr(root, "expressions") else 0
    return {
        "sql_tables": len(tables),
        "sql_joins": joins,
        "sql_group_by": group_by,
        "sql_order_by": order_by,
        "sql_limit": limit,
        "sql_subqueries": subqueries,
        "sql_aggregates": aggregates,
        "sql_select_exprs": select_exprs,
        "sql_star": star,
    }


def _trace_features(events: list[dict]) -> dict[str, Any]:
    durations: dict[str, float] = {}
    errors = 0
    for event in events:
        stage = str(event.get("stage", ""))
        durations[stage] = durations.get(stage, 0.0) + float(event.get("duration_ms", 0.0))
        if event.get("error"):
            errors += 1
    return {
        "trace_generate_ms": round(durations.get("sql_generator", 0.0), 3),
        "trace_validate_ms": round(durations.get("sql_validator", 0.0), 3),
        "trace_execute_ms": round(durations.get("query_executor", 0.0), 3),
        "trace_total_ms": round(sum(durations.values()), 3),
        "trace_errors": errors,
    }


def select_per_db(cases: list[EvalCase], per_db: int) -> list[EvalCase]:
    groups: dict[str, list[EvalCase]] = {}
    for case in cases:
        groups.setdefault(case.policy.database_name, []).append(case)
    selected: list[EvalCase] = []
    difficulty_order = {"challenging": 0, "moderate": 1, "simple": 2, "": 3}
    for db_id in sorted(groups):
        ordered = sorted(groups[db_id], key=lambda case: (difficulty_order.get(case.difficulty, 3), case.id))
        chosen: list[EvalCase] = []
        buckets: dict[str, list[EvalCase]] = {}
        for case in ordered:
            buckets.setdefault(case.difficulty or "unknown", []).append(case)
        keys = sorted(buckets, key=lambda key: difficulty_order.get(key, 3))
        while len(chosen) < per_db:
            progressed = False
            for key in keys:
                if buckets[key] and len(chosen) < per_db:
                    chosen.append(buckets[key].pop(0))
                    progressed = True
            if not progressed:
                break
        selected.extend(chosen)
    return selected


# ----------------------------------------------------------------------
# Policy training / evaluation
# ----------------------------------------------------------------------
_NUMERIC_EXCLUDE = {"initial_correct", "initial_error", "initial_error_stage", "probe_error"}


def _encode(records: list[dict]) -> tuple[list[list[float]], list[str]]:
    error_codes = sorted({record["features"].get("initial_error", "NONE") for record in records}
                         | {record["features"].get("probe_error", "NONE") for record in records})
    error_stages = sorted({record["features"].get("initial_error_stage", "NONE") for record in records})
    numeric_keys = sorted(
        key
        for key in records[0]["features"]
        if key not in _NUMERIC_EXCLUDE
        and key not in {"initial_error", "initial_error_stage", "probe_error"}
    )
    names = list(numeric_keys) + [f"err={code}" for code in error_codes] + [f"stage={stage}" for stage in error_stages]
    rows: list[list[float]] = []
    for record in records:
        features = record["features"]
        row = [float(features.get(key, 0.0) or 0.0) for key in numeric_keys]
        row += [1.0 if features.get("initial_error", "NONE") == code else 0.0 for code in error_codes]
        row += [1.0 if features.get("initial_error_stage", "NONE") == stage else 0.0 for stage in error_stages]
        rows.append(row)
    return rows, names


def _cost(record: dict, action: str) -> float:
    if action == "accept":
        return 0.0
    if action == "repair":
        return float(record["actions"].get("repair", {}).get("cost", 0.0) or 0.0)
    if action == "resample":
        return float(record["actions"].get("resample", {}).get("cost", 0.0) or 0.0)
    if action == "escalate":
        return float(record["actions"].get("escalate", {}).get("cost", 0.0) or 0.0)
    return 0.0


def _action_correct(record: dict, action: str) -> bool:
    return bool(record["actions"].get(action, {}).get("correct", False))


def _available(record: dict, action: str) -> bool:
    return bool(record["actions"].get(action, {}).get("available", False))


def _utility_with_scale(correct: bool, cost: float, scale: float, weight: float) -> float:
    return (1.0 if correct else 0.0) - weight * (cost / max(1.0, scale))


def _baseline(record: dict, name: str) -> tuple[bool, float, str]:
    initial_cost = max(1.0, float(record["initial"]["tokens"]))
    observation = float(record.get("observation_cost", initial_cost))
    if name == "weak":
        return bool(record["initial"]["correct"]), initial_cost, "accept"
    if name == "strong":
        # Always-strong baseline: no weak observation, pay only the strong call.
        if _available(record, "escalate"):
            return _action_correct(record, "escalate"), _cost(record, "escalate"), "escalate"
        return bool(record["initial"]["correct"]), initial_cost, "accept"
    if name == "fixed_repair":
        if _available(record, "repair"):
            return _action_correct(record, "repair"), initial_cost + _cost(record, "repair"), "repair"
        return bool(record["initial"]["correct"]), initial_cost, "accept"
    if name == "resample":
        if _available(record, "resample"):
            return _action_correct(record, "resample"), observation + _cost(record, "resample"), "resample"
        return bool(record["initial"]["correct"]), observation, "accept"
    if name == "escalate":
        if _available(record, "escalate"):
            return _action_correct(record, "escalate"), observation + _cost(record, "escalate"), "escalate"
        return bool(record["initial"]["correct"]), observation, "accept"
    raise ValueError(name)


def _oracle(record: dict) -> tuple[bool, float, str]:
    initial_cost = max(1.0, float(record["initial"]["tokens"]))
    observation = float(record.get("observation_cost", initial_cost))
    options = [("accept", bool(record["initial"]["correct"]), observation)]
    if _available(record, "repair"):
        options.append(("repair", _action_correct(record, "repair"), initial_cost + _cost(record, "repair")))
    if _available(record, "resample"):
        options.append(("resample", _action_correct(record, "resample"), observation + _cost(record, "resample")))
    if _available(record, "escalate"):
        options.append(("escalate", _action_correct(record, "escalate"), observation + _cost(record, "escalate")))
    correct_options = [item for item in options if item[1]]
    chosen = min(correct_options, key=lambda item: item[2]) if correct_options else min(options, key=lambda item: item[2])
    return chosen[1], chosen[2], chosen[0]


def _aggregate(rows: list[dict[str, Any]], strategy: str) -> dict[str, Any]:
    n = len(rows)
    correct = sum(1 for row in rows if row["correct"])
    low, high = wilson_interval(correct, n)
    costs = [row["cost"] for row in rows]
    actions = {}
    for row in rows:
        actions[row["action"]] = actions.get(row["action"], 0) + 1
    return {
        "strategy": strategy,
        "n": n,
        "correct": correct,
        "accuracy": round(correct / n, 4) if n else None,
        "accuracy_ci95": [None if low is None else round(low, 4), None if high is None else round(high, 4)],
        "avg_cost": round(mean(costs), 2) if costs else None,
        "cost_per_correct": round(sum(costs) / correct, 2) if correct else None,
        "action_counts": actions,
    }


ROUTER_FEATURES = (
    "schema_tables",
    "schema_columns",
    "sql_tables",
    "sql_joins",
    "sql_group_by",
    "sql_aggregates",
    "agreement",
    "initial_valid",
    "row_count",
    "contract_violations",
)


def _router_matrix(records: list[dict]) -> list[list[float]]:
    return [[float(record["features"].get(key, 0.0) or 0.0) for key in ROUTER_FEATURES]
            for record in records]


def _policy_outcome(record: dict, escalate: bool) -> tuple[bool, float, str]:
    if escalate and _available(record, "escalate"):
        return (_action_correct(record, "escalate"),
                float(record.get("observation_cost", 0.0)) + _cost(record, "escalate"),
                "escalate")
    return (bool(record["initial"]["correct"]),
            float(record.get("observation_cost", 0.0)),
            "accept")


def train_and_evaluate(
    records: list[dict],
    *,
    cost_scale: float = 0.01,
    folds: int = 5,
    seed: int = 0,
    fixed_threshold: float | None = None,
) -> dict[str, Any]:
    """Train a cost-aware strong-model router from trace features.

    Label: `strong_help = strong_correct and not weak_correct`. A shallow decision tree
    predicts this label; a threshold is selected on each training fold to maximize
    `accuracy - cost_weight * cost`. Test DBs are held out via GroupKFold.
    """
    from sklearn.model_selection import GroupKFold
    from sklearn.tree import DecisionTreeClassifier

    groups = [record["db_id"] for record in records]
    n_splits = min(folds, len(set(groups)))
    scale = mean(max(1.0, float(record["initial"]["tokens"])) for record in records)
    thresholds = [index / 20.0 for index in range(2, 19)]
    policy_rows: list[dict[str, Any]] = []
    baseline_rows: dict[str, list[dict[str, Any]]] = {
        name: [] for name in ("weak", "strong", "fixed_repair", "resample", "escalate", "oracle")
    }
    chosen_thresholds: list[float] = []

    for train_idx, test_idx in GroupKFold(n_splits=n_splits).split(records, groups=groups):
        train_records = [records[i] for i in train_idx]
        test_records = [records[i] for i in test_idx]
        train_usable = [record for record in train_records if _available(record, "escalate")]
        labels = [int(bool(_action_correct(r, "escalate")) and not r["initial"]["correct"]) for r in train_usable]
        model = None
        if len(train_usable) >= 4 and len(set(labels)) >= 2:
            model = DecisionTreeClassifier(max_depth=2, class_weight="balanced", random_state=seed)
            model.fit(_router_matrix(train_usable), labels)

        threshold = 0.5 if fixed_threshold is None else fixed_threshold
        if model is not None and fixed_threshold is None:
            train_probs = model.predict_proba(_router_matrix(train_usable))[:, 1]
            best_score = -1e18
            for candidate in thresholds:
                score = 0.0
                for record, probability in zip(train_usable, train_probs):
                    correct, cost, _ = _policy_outcome(record, probability >= candidate)
                    score += (1.0 if correct else 0.0) - cost_scale * (cost / max(1.0, scale))
                if score > best_score:
                    best_score, threshold = score, candidate
        chosen_thresholds.append(threshold)

        test_probs = [0.0] * len(test_records) if model is None else model.predict_proba(_router_matrix(test_records))[:, 1]
        for record, probability in zip(test_records, test_probs):
            escalate = bool(probability >= threshold) and _available(record, "escalate")
            correct, cost, action = _policy_outcome(record, escalate)
            policy_rows.append({"case_id": record["case_id"], "db_id": record["db_id"],
                                "correct": correct, "cost": cost, "action": action,
                                "strong_help_prob": round(float(probability), 4)})
            for name in baseline_rows:
                if name == "oracle":
                    c, cost_value, chosen = _oracle(record)
                else:
                    c, cost_value, chosen = _baseline(record, name)
                baseline_rows[name].append({"case_id": record["case_id"], "db_id": record["db_id"],
                                            "correct": c, "cost": cost_value, "action": chosen})

    result = {
        "n": len(records),
        "folds": n_splits,
        "cost_weight": cost_scale,
        "cost_scale_tokens": round(scale, 2),
        "router_features": list(ROUTER_FEATURES),
        "tree_max_depth": 2,
        "thresholds_per_fold": chosen_thresholds,
        "db_count": len(set(groups)),
        "policy": _aggregate(policy_rows, "policy"),
        "baselines": {name: _aggregate(rows, name) for name, rows in baseline_rows.items()},
        "_policy_rows": policy_rows,
    }

    usable = [record for record in records if _available(record, "escalate")]
    final_model = None
    final_threshold = 0.5
    if usable:
        labels = [int(bool(_action_correct(r, "escalate")) and not r["initial"]["correct"]) for r in usable]
        if len(set(labels)) >= 2:
            final_model = DecisionTreeClassifier(max_depth=2, class_weight="balanced", random_state=seed)
            final_model.fit(_router_matrix(usable), labels)
            probs = final_model.predict_proba(_router_matrix(usable))[:, 1]
            best_score = -1e18
            for candidate in thresholds:
                score = 0.0
                for record, probability in zip(usable, probs):
                    correct, cost, _ = _policy_outcome(record, probability >= candidate)
                    score += (1.0 if correct else 0.0) - cost_scale * (cost / max(1.0, scale))
                if score > best_score:
                    best_score, final_threshold = score, candidate
    result["_models"] = {"router": final_model}
    result["_feature_names"] = list(ROUTER_FEATURES)
    result["_threshold"] = final_threshold
    return result


def save_report(result: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    serializable = {key: value for key, value in result.items() if not key.startswith("_")}
    (out_dir / "policy_report.json").write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
    models = result.get("_models", {})
    router = models.get("router") if isinstance(models, dict) else None
    if router is not None:
        from sklearn.tree import export_text

        (out_dir / "policy_tree.txt").write_text(
            export_text(router, feature_names=list(result.get("_feature_names") or [])),
            encoding="utf-8",
        )
    with (out_dir / "policy_models.pkl").open("wb") as handle:
        pickle.dump(
            {
                "models": models,
                "feature_names": result.get("_feature_names"),
                "threshold": result.get("_threshold"),
                "cost_scale_tokens": result.get("cost_scale_tokens"),
            },
            handle,
        )
    lines = ["# Trace-driven cost-sensitive policy", "", f"- n={result['n']}, folds={result['folds']}, cost_weight={result['cost_weight']}", "",
             "| strategy | correct | accuracy | 95% CI | avg cost | cost/correct | actions |",
             "|---|---:|---:|---|---:|---:|---|",
             "",
             f"> Router: depth={result['tree_max_depth']}, thresholds per fold={result['thresholds_per_fold']}, "
             f"features={result['router_features']}"]
    strategies = [result["policy"]] + [result["baselines"][name] for name in
                                       ("weak", "strong", "fixed_repair", "resample", "escalate", "oracle")]
    for item in strategies:
        lines.append(
            f"| {item['strategy']} | {item['correct']}/{item['n']} | {item['accuracy']} | "
            f"{item['accuracy_ci95']} | {item['avg_cost']} | {item['cost_per_correct']} | {item['action_counts']} |"
        )
    (out_dir / "policy_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _load_cases(args) -> list[EvalCase]:
    if args.dataset == "bird":
        cases = load_bird_cases(
            Path(args.bird_dir),
            limit=None,
            difficulties={item.strip().lower() for item in args.difficulty.split(",") if item.strip()} or None,
        )
    else:
        cases = load_ecommerce_cases(
            DEFAULT_ECOMMERCE_BENCHMARK,
            db_path=Path(args.db),
            policy_path=Path(args.policy),
        )
    if args.per_db:
        cases = select_per_db(cases, args.per_db)
    if args.limit:
        cases = cases[: args.limit]
    return cases


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Trace-driven cost-sensitive SQL action policy")
    sub = parser.add_subparsers(dest="command", required=True)

    collect = sub.add_parser("collect")
    collect.add_argument("--dataset", choices=["bird", "ecommerce"], default="bird")
    collect.add_argument("--bird-dir", default=str(PROJECT_ROOT / "data" / "bird"))
    collect.add_argument("--db", default=str(DEFAULT_BENCHMARK_DB_PATH))
    collect.add_argument("--policy", default=str(DEFAULT_BENCHMARK_POLICY_PATH))
    collect.add_argument("--per-db", type=int, default=8)
    collect.add_argument("--limit", type=int, default=None)
    collect.add_argument("--difficulty", default="")
    collect.add_argument("--llm", choices=["mock", "real"], default="real")
    collect.add_argument("--weak-model", default=None)
    collect.add_argument("--strong-model", default=None)
    collect.add_argument("--k", type=int, default=3)
    collect.add_argument("--strong-ratio", type=float, default=10.0)
    collect.add_argument("--schema-linking", action="store_true")
    collect.add_argument("--max-rows", type=int, default=1000)
    collect.add_argument("--timeout", type=float, default=10.0)
    collect.add_argument("--out", default=str(DEFAULT_DATA))
    collect.add_argument("--resume", action="store_true", help="skip case ids already present in --out")
    collect.add_argument("--strict", action="store_true", help="abort on the first case error")

    train = sub.add_parser("train")
    train.add_argument("--data", default=str(DEFAULT_DATA))
    train.add_argument("--out", default=str(DEFAULT_OUT))
    train.add_argument("--folds", type=int, default=5)
    train.add_argument("--cost-weight", type=float, default=0.01)
    train.add_argument("--threshold", type=float, default=None)
    train.add_argument("--seed", type=int, default=0)

    sweep = sub.add_parser("sweep")
    sweep.add_argument("--data", default=str(DEFAULT_DATA))
    sweep.add_argument("--out", default=str(DEFAULT_OUT))
    sweep.add_argument("--folds", type=int, default=5)
    sweep.add_argument("--weights", default="0,0.005,0.01,0.02,0.05")
    sweep.add_argument("--seed", type=int, default=0)

    args = parser.parse_args(argv)
    if args.command == "sweep":
        records = [json.loads(line) for line in Path(args.data).read_text(encoding="utf-8").splitlines() if line.strip()]
        weights = [float(item) for item in args.weights.split(",") if item.strip()]
        rows = []
        for weight in weights:
            result = train_and_evaluate(records, cost_scale=weight, folds=args.folds, seed=args.seed)
            rows.append({
                "cost_weight": weight,
                "correct": result["policy"]["correct"],
                "accuracy": result["policy"]["accuracy"],
                "accuracy_ci95": result["policy"]["accuracy_ci95"],
                "avg_cost": result["policy"]["avg_cost"],
                "cost_per_correct": result["policy"]["cost_per_correct"],
                "actions": result["policy"]["action_counts"],
                "thresholds": result["thresholds_per_fold"],
            })
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "policy_pareto.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = ["cost_weight,correct,accuracy,avg_cost,cost_per_correct,actions,thresholds"]
        for row in rows:
            actions = str(row['actions']).replace('"', "'")
            thresholds = str(row['thresholds']).replace('"', "'")
            lines.append(
                f"{row['cost_weight']},{row['correct']},{row['accuracy']},{row['avg_cost']},"
                f"{row['cost_per_correct']},\"{actions}\",\"{thresholds}\""
            )
        (out_dir / "policy_pareto.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if args.command == "collect":
        cases = _load_cases(args)
        tiers, _ = build_tiers(
            cases,
            llm_mode=args.llm,
            profile="invalid",
            weak_model=args.weak_model,
            strong_model=args.strong_model,
            strong_price_ratio=args.strong_ratio,
            policy_for_redaction=cases[0].policy,
        )
        collector = TraceCollector(
            schema_linking=args.schema_linking,
            top_k=6,
            max_rows=args.max_rows,
            timeout_s=args.timeout,
            strong_price_ratio=args.strong_ratio,
        )
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        existing_ids: set[str] = set()
        mode = "w"
        if args.resume and out_path.exists():
            mode = "a"
            for line in out_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    existing_ids.add(str(json.loads(line)["case_id"]))
                except Exception:
                    continue
            cases = [case for case in cases if case.id not in existing_ids]
            print(f"resume: {len(existing_ids)} existing, {len(cases)} remaining", flush=True)
        failures = 0
        with out_path.open(mode, encoding="utf-8") as handle:
            for index, case in enumerate(cases, 1):
                try:
                    record = collector.collect_case(case, tiers)
                except Exception as exc:
                    failures += 1
                    print(f"SKIP {case.policy.database_name}/{case.id}: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
                    if args.strict:
                        raise
                    continue
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                print(f"[{index}/{len(cases)}] {case.policy.database_name}/{case.id} "
                      f"initial={record['initial']['correct']} actions={record['actions']}", flush=True)
        print(f"wrote {out_path} (skipped {failures})")
    else:
        records = [json.loads(line) for line in Path(args.data).read_text(encoding="utf-8").splitlines() if line.strip()]
        result = train_and_evaluate(
            records,
            cost_scale=args.cost_weight,
            folds=args.folds,
            seed=args.seed,
            fixed_threshold=args.threshold,
        )
        save_report(result, Path(args.out))
        print(json.dumps({key: value for key, value in result.items() if not key.startswith("_")},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()