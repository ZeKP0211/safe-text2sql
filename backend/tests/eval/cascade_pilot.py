"""Efficient-inference pilot: FrugalGPT-style cascade + execution verification.

This is a **controlled simulation** of two LLM tiers because the repository has no API key and
no local instruction model. The track-A SQLValidator/QueryExecutor are real, so validity checks
and SQL execution are genuine; the weak/strong model *behaviour* and token prices are simulated.

Paper basis:
- FrugalGPT (arXiv:2305.05176): query cheap LLMs first, escalate only when a scorer is not
  confident; reported up to 98% cost reduction at GPT-4-level accuracy.
- LEVER (arXiv:2302.08468): verify programs with their execution results; a learned verifier
  improves language-to-code by 4.6-10.9% (code-davinci-002). Here we use the hard validator +
  executor as a (weaker) verifier: it catches invalid SQL but NOT valid-but-wrong SQL.
- Self-Consistency (arXiv:2203.11171): sample multiple reasoning paths and aggregate; reported
  +17.9% on GSM8K. Here execution-result agreement across K samples is used as an uncertainty
  signal to decide escalation.

Strategies:
- weak: one weak-model call.
- strong: one strong-model call.
- cascade: weak -> validate/execute -> accept if valid, else strong (FrugalGPT).
- agreement: K weak samples -> execute all -> accept only if all valid and agree, else strong.

Two weak-model failure profiles (same 6 hard cases):
- invalid: weak emits a bad table name -> validator catches -> cascade escalates.
- semantic: weak emits valid but wrong SQL (missing status/date filters) -> validator passes ->
  cascade cannot detect it; agreement escalates only if the K samples disagree.

Run:
    python -m backend.tests.eval.cascade_pilot --profile both --k 3 --strong-ratio 10
"""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Optional

from backend.adapters.database import SQLiteAdapter
from backend.config import load_schema_policy
from backend.contracts import ExecutionResult, QueryContext, QueryRequest, StageStatus
from backend.stages.executor import QueryExecutor
from backend.stages.generator import SQLGenerator
from backend.stages.presenter import ResultPresenter
from backend.stages.schema_provider import SchemaProvider
from backend.stages.validator import SQLValidator
from backend.stubs import StubLLMAdapter
from backend.tests.eval.judge import JudgeConfig, compare_results
from backend.tests.eval.metrics import wilson_interval
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BENCHMARK_PATH = Path(__file__).resolve().parent / "benchmark.json"
DEFAULT_OUT = PROJECT_ROOT / "docs" / "evaluation" / "runs" / "cascade_pilot"

HARD_CASES = ("BM-15", "BM-16", "BM-17", "BM-21", "BM-26", "BM-29")

# Valid-but-wrong variants used by the "semantic" profile. They execute successfully but differ
# from the gold result, so a validity-only verifier cannot reject them.
SEMANTIC_VARIANTS: dict[str, list[str]] = {
    "BM-15": [
        "SELECT payment_method, COUNT(*) AS order_count, ROUND(SUM(total_amount), 2) AS total_sales "
        "FROM orders GROUP BY payment_method ORDER BY total_sales DESC;",
        "SELECT payment_method, COUNT(*) AS order_count, ROUND(SUM(total_amount), 2) AS total_sales "
        "FROM orders WHERE status IN ('completed', 'shipped') GROUP BY payment_method ORDER BY total_sales DESC;",
        "SELECT payment_method, COUNT(*) AS order_count, ROUND(SUM(total_amount), 2) AS total_sales "
        "FROM orders WHERE status <> 'cancelled' GROUP BY payment_method ORDER BY total_sales DESC;",
    ],
    "BM-16": [
        "SELECT c.name AS category_name, ROUND(SUM(oi.subtotal), 2) AS category_sales "
        "FROM order_items oi JOIN orders o ON oi.order_id = o.id "
        "JOIN products p ON oi.product_id = p.id JOIN categories c ON p.category_id = c.id "
        "GROUP BY c.name ORDER BY category_sales DESC;",
        "SELECT c.name AS category_name, ROUND(SUM(oi.subtotal), 2) AS category_sales "
        "FROM order_items oi JOIN orders o ON oi.order_id = o.id "
        "JOIN products p ON oi.product_id = p.id JOIN categories c ON p.category_id = c.id "
        "WHERE o.status IN ('completed', 'shipped') GROUP BY c.name ORDER BY category_sales DESC;",
        "SELECT c.name AS category_name, ROUND(SUM(oi.subtotal), 2) AS category_sales "
        "FROM order_items oi JOIN orders o ON oi.order_id = o.id "
        "JOIN products p ON oi.product_id = p.id JOIN categories c ON p.category_id = c.id "
        "WHERE o.status <> 'cancelled' GROUP BY c.name ORDER BY category_sales DESC;",
    ],
    "BM-17": [
        "SELECT cu.region, COUNT(o.id) AS order_count, ROUND(SUM(o.total_amount), 2) AS total_spent "
        "FROM orders o JOIN customers cu ON o.customer_id = cu.id "
        "GROUP BY cu.region ORDER BY total_spent DESC;",
        "SELECT cu.region, COUNT(o.id) AS order_count, ROUND(SUM(o.total_amount), 2) AS total_spent "
        "FROM orders o JOIN customers cu ON o.customer_id = cu.id "
        "WHERE o.status IN ('completed', 'shipped') GROUP BY cu.region ORDER BY total_spent DESC;",
        "SELECT cu.region, COUNT(o.id) AS order_count, ROUND(SUM(o.total_amount), 2) AS total_spent "
        "FROM orders o JOIN customers cu ON o.customer_id = cu.id "
        "WHERE o.status <> 'cancelled' GROUP BY cu.region ORDER BY total_spent DESC;",
    ],
    "BM-21": [
        "SELECT cu.name AS customer_name, cu.city, ROUND(SUM(o.total_amount), 2) AS total_spent "
        "FROM orders o JOIN customers cu ON o.customer_id = cu.id "
        "GROUP BY cu.id, cu.name, cu.city ORDER BY total_spent DESC LIMIT 5;",
        "SELECT cu.name AS customer_name, cu.city, ROUND(SUM(o.total_amount), 2) AS total_spent "
        "FROM orders o JOIN customers cu ON o.customer_id = cu.id "
        "WHERE o.status IN ('completed', 'shipped') "
        "GROUP BY cu.id, cu.name, cu.city ORDER BY total_spent DESC LIMIT 5;",
        "SELECT cu.name AS customer_name, cu.city, ROUND(SUM(o.total_amount), 2) AS total_spent "
        "FROM orders o JOIN customers cu ON o.customer_id = cu.id "
        "WHERE o.status <> 'cancelled' "
        "GROUP BY cu.id, cu.name, cu.city ORDER BY total_spent DESC LIMIT 5;",
    ],
    "BM-26": [
        "SELECT strftime('%Y-%m', order_date) AS order_month, ROUND(SUM(total_amount), 2) AS monthly_sales "
        "FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-12-31' "
        "GROUP BY order_month ORDER BY order_month ASC;",
        "SELECT strftime('%Y-%m', order_date) AS order_month, ROUND(SUM(total_amount), 2) AS monthly_sales "
        "FROM orders WHERE status IN ('completed', 'shipped') "
        "AND order_date BETWEEN '2025-01-01' AND '2025-12-31' "
        "GROUP BY order_month ORDER BY order_month ASC;",
        "SELECT strftime('%Y-%m', order_date) AS order_month, ROUND(SUM(total_amount), 2) AS monthly_sales "
        "FROM orders WHERE status <> 'cancelled' "
        "AND order_date BETWEEN '2025-01-01' AND '2025-12-31' "
        "GROUP BY order_month ORDER BY order_month ASC;",
    ],
    "BM-29": [
        "SELECT order_no, order_date, total_amount FROM orders "
        "WHERE order_date >= '2025-04-01' AND order_date <= '2025-06-30' ORDER BY order_date ASC;",
        "SELECT order_no, order_date, total_amount FROM orders "
        "WHERE status IN ('completed', 'shipped') "
        "AND order_date >= '2025-04-01' AND order_date <= '2025-06-30' ORDER BY order_date ASC;",
        "SELECT order_no, order_date, total_amount FROM orders "
        "WHERE order_date >= '2024-07-01' AND order_date <= '2024-09-30' ORDER BY order_date ASC;",
    ],
}


@dataclass
class Attempt:
    sql: str
    valid: bool
    correct: bool
    error_code: Optional[str]
    signature: Optional[tuple]
    tool_ms: float


@dataclass
class StrategyStats:
    name: str
    n: int = 0
    correct: int = 0
    weak_calls: int = 0
    strong_calls: int = 0
    weak_prompt_tokens: int = 0
    weak_completion_tokens: int = 0
    strong_prompt_tokens: int = 0
    strong_completion_tokens: int = 0
    tool_ms: list[float] = field(default_factory=list)
    escalation_cases: list[str] = field(default_factory=list)

    def add(self, *, correct: bool, weak: int, strong: int, weak_tokens: tuple[int, int],
            strong_tokens: tuple[int, int], tool_ms: float, escalated: bool, case_id: str) -> None:
        self.n += 1
        self.correct += int(correct)
        self.weak_calls += weak
        self.strong_calls += strong
        self.weak_prompt_tokens += weak_tokens[0]
        self.weak_completion_tokens += weak_tokens[1]
        self.strong_prompt_tokens += strong_tokens[0]
        self.strong_completion_tokens += strong_tokens[1]
        self.tool_ms.append(tool_ms)
        if escalated:
            self.escalation_cases.append(case_id)


class SimulatedCascade:
    def __init__(self, *, profile: str, k: int, strong_price_ratio: float) -> None:
        self.profile = profile
        self.k = max(1, k)
        self.strong_price_ratio = max(1.0, strong_price_ratio)
        self.policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
        self.cases = json.loads(DEFAULT_BENCHMARK_PATH.read_text(encoding="utf-8"))["cases"]
        self.adapter = SQLiteAdapter(
            DEFAULT_BENCHMARK_DB_PATH,
            policy=self.policy,
            default_max_rows=100,
            default_timeout_seconds=5.0,
        )
        self.schema = SchemaProvider(self.adapter, self.policy)
        self.validator = SQLValidator(self.policy)
        self.executor = QueryExecutor(self.adapter, default_max_rows=100, default_timeout_seconds=5.0)
        self.presenter = ResultPresenter()
        self.judge = JudgeConfig()
        self.expected = {
            case["id"]: self.adapter.execute_readonly(case["gold_sql"], max_rows=100, timeout_seconds=5.0)
            for case in self.cases
        }
        self._prompt_tokens = self._compute_prompt_tokens()

    def _compute_prompt_tokens(self) -> dict[str, int]:
        dummy = SQLGenerator(StubLLMAdapter())
        tokens: dict[str, int] = {}
        for case in self.cases:
            ctx = QueryContext(
                request=QueryRequest(question=case["question"], max_rows=100),
                dialect=self.policy.dialect,
            )
            assert self.schema.run(ctx).status == StageStatus.SUCCESS
            system_prompt, user_prompt = dummy.build_prompts(ctx)
            tokens[case["id"]] = max(1, (len(system_prompt) + len(user_prompt)) // 4)
        return tokens

    # ------------------------------------------------------------------
    # Simulated model behaviour
    # ------------------------------------------------------------------
    def weak_sql(self, case: dict, sample: int = 0) -> str:
        if case["id"] not in HARD_CASES:
            return case["gold_sql"]
        if self.profile == "invalid":
            return f"SELECT * FROM missing_table_{case['id']};"
        variants = SEMANTIC_VARIANTS[case["id"]]
        return variants[sample % len(variants)]

    @staticmethod
    def strong_sql(case: dict) -> str:
        return case["gold_sql"]

    # ------------------------------------------------------------------
    # Real pipeline verification
    # ------------------------------------------------------------------
    def attempt(self, case: dict, sql: str) -> Attempt:
        import time

        started = time.perf_counter()
        ctx = QueryContext(
            request=QueryRequest(question=case["question"], max_rows=100),
            dialect=self.policy.dialect,
        )
        schema_result = self.schema.run(ctx)
        if schema_result.status != StageStatus.SUCCESS:
            return Attempt(sql, False, False, ctx.last_error.code.value if ctx.last_error else None, None,
                           (time.perf_counter() - started) * 1000)

        ctx.candidate_sql = sql
        validation = self.validator.run(ctx)
        if validation.status != StageStatus.SUCCESS:
            return Attempt(sql, False, False, ctx.last_error.code.value if ctx.last_error else None, None,
                           (time.perf_counter() - started) * 1000)

        execution = self.executor.run(ctx)
        if execution.status != StageStatus.SUCCESS:
            return Attempt(sql, False, False, ctx.last_error.code.value if ctx.last_error else None, None,
                           (time.perf_counter() - started) * 1000)

        self.presenter.run(ctx)
        result = ctx.execution_result
        assert result is not None
        verdict = compare_results(
            result,
            self.expected[case["id"]],
            require_order=bool(case.get("order_sensitive")),
            cfg=self.judge,
        )
        return Attempt(
            sql,
            True,
            verdict.correct,
            None,
            self._signature(result),
            (time.perf_counter() - started) * 1000,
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

    # ------------------------------------------------------------------
    # Strategies
    # ------------------------------------------------------------------
    def run_strategy(self, name: str) -> StrategyStats:
        stats = StrategyStats(name)
        for case in self.cases:
            case_id = case["id"]
            prompt_tokens = self._prompt_tokens[case_id]
            if name == "weak":
                sql = self.weak_sql(case)
                attempt = self.attempt(case, sql)
                completion = max(1, len(sql) // 4)
                stats.add(
                    correct=attempt.correct, weak=1, strong=0,
                    weak_tokens=(prompt_tokens, completion), strong_tokens=(0, 0),
                    tool_ms=attempt.tool_ms, escalated=False, case_id=case_id,
                )
            elif name == "strong":
                sql = self.strong_sql(case)
                attempt = self.attempt(case, sql)
                completion = max(1, len(sql) // 4)
                stats.add(
                    correct=attempt.correct, weak=0, strong=1,
                    weak_tokens=(0, 0), strong_tokens=(prompt_tokens, completion),
                    tool_ms=attempt.tool_ms, escalated=False, case_id=case_id,
                )
            elif name == "cascade":
                weak_sql = self.weak_sql(case, 0)
                weak_attempt = self.attempt(case, weak_sql)
                if weak_attempt.valid:
                    completion = max(1, len(weak_sql) // 4)
                    stats.add(
                        correct=weak_attempt.correct, weak=1, strong=0,
                        weak_tokens=(prompt_tokens, completion), strong_tokens=(0, 0),
                        tool_ms=weak_attempt.tool_ms, escalated=False, case_id=case_id,
                    )
                else:
                    strong_sql = self.strong_sql(case)
                    strong_attempt = self.attempt(case, strong_sql)
                    completion = max(1, len(strong_sql) // 4)
                    stats.add(
                        correct=strong_attempt.correct, weak=1, strong=1,
                        weak_tokens=(prompt_tokens, max(1, len(weak_sql) // 4)),
                        strong_tokens=(prompt_tokens, completion),
                        tool_ms=weak_attempt.tool_ms + strong_attempt.tool_ms,
                        escalated=True, case_id=case_id,
                    )
            elif name == "agreement":
                attempts = [self.attempt(case, self.weak_sql(case, sample)) for sample in range(self.k)]
                signatures = {attempt.signature for attempt in attempts}
                unanimous = (
                    all(attempt.valid for attempt in attempts)
                    and len(signatures) == 1
                    and None not in signatures
                )
                weak_completion = sum(max(1, len(attempt.sql) // 4) for attempt in attempts)
                weak_tool_ms = sum(attempt.tool_ms for attempt in attempts)
                if unanimous:
                    stats.add(
                        correct=attempts[0].correct, weak=self.k, strong=0,
                        weak_tokens=(prompt_tokens * self.k, weak_completion),
                        strong_tokens=(0, 0), tool_ms=weak_tool_ms,
                        escalated=False, case_id=case_id,
                    )
                else:
                    strong_sql = self.strong_sql(case)
                    strong_attempt = self.attempt(case, strong_sql)
                    completion = max(1, len(strong_sql) // 4)
                    stats.add(
                        correct=strong_attempt.correct, weak=self.k, strong=1,
                        weak_tokens=(prompt_tokens * self.k, weak_completion),
                        strong_tokens=(prompt_tokens, completion),
                        tool_ms=weak_tool_ms + strong_attempt.tool_ms,
                        escalated=True, case_id=case_id,
                    )
            else:
                raise ValueError(f"unknown strategy: {name}")
        return stats

    def cost_units(self, stats: StrategyStats) -> float:
        weak = stats.weak_prompt_tokens + stats.weak_completion_tokens
        strong = stats.strong_prompt_tokens + stats.strong_completion_tokens
        return round(weak * 1.0 + strong * self.strong_price_ratio, 1)

    def summary(self, stats: StrategyStats) -> dict:
        low, high = wilson_interval(stats.correct, stats.n)
        return {
            "strategy": stats.name,
            "n": stats.n,
            "correct": stats.correct,
            "accuracy": round(stats.correct / stats.n, 4) if stats.n else None,
            "accuracy_ci95": [None if low is None else round(low, 4), None if high is None else round(high, 4)],
            "weak_calls": stats.weak_calls,
            "strong_calls": stats.strong_calls,
            "total_calls": stats.weak_calls + stats.strong_calls,
            "weak_tokens": stats.weak_prompt_tokens + stats.weak_completion_tokens,
            "strong_tokens": stats.strong_prompt_tokens + stats.strong_completion_tokens,
            "cost_units": self.cost_units(stats),
            "tool_ms_mean": round(mean(stats.tool_ms), 3) if stats.tool_ms else None,
            "escalated_cases": stats.escalation_cases,
        }


def run(profile: str, k: int, strong_ratio: float, out_dir: Path) -> dict:
    sim = SimulatedCascade(profile=profile, k=k, strong_price_ratio=strong_ratio)
    strategies = ["weak", "strong", "cascade", "agreement"]
    results = [sim.summary(sim.run_strategy(name)) for name in strategies]
    payload = {
        "profile": profile,
        "n": len(sim.cases),
        "hard_cases": list(HARD_CASES),
        "agreement_k": k,
        "strong_price_ratio": strong_ratio,
        "cost_formula": "weak_tokens*1 + strong_tokens*strong_price_ratio",
        "caveat": (
            "Controlled simulation: real validator/executor, simulated weak/strong model behaviour "
            "and prices; not a real-model benchmark."
        ),
        "results": results,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{profile}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / f"{profile}.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["profile", "strategy", "n", "correct", "accuracy", "ci_low", "ci_high",
             "weak_calls", "strong_calls", "weak_tokens", "strong_tokens", "cost_units", "tool_ms_mean"]
        )
        for item in results:
            writer.writerow(
                [profile, item["strategy"], item["n"], item["correct"], item["accuracy"],
                 item["accuracy_ci95"][0], item["accuracy_ci95"][1], item["weak_calls"],
                 item["strong_calls"], item["weak_tokens"], item["strong_tokens"],
                 item["cost_units"], item["tool_ms_mean"]]
            )
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Cascade pilot (FrugalGPT + execution verification)")
    parser.add_argument("--profile", choices=["invalid", "semantic", "both"], default="both")
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--strong-ratio", type=float, default=10.0)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()

    profiles = ["invalid", "semantic"] if args.profile == "both" else [args.profile]
    for profile in profiles:
        payload = run(profile, args.k, args.strong_ratio, Path(args.out))
        print(f"\n== profile={profile} (n={payload['n']}) ==")
        print(f"{'strategy':<10} {'acc':>7} {'weak':>5} {'strong':>6} {'cost':>10} {'tool_ms':>8}")
        for item in payload["results"]:
            print(
                f"{item['strategy']:<10} {item['accuracy']:>7} {item['weak_calls']:>5} "
                f"{item['strong_calls']:>6} {item['cost_units']:>10} {item['tool_ms_mean']:>8}"
            )


if __name__ == "__main__":
    main()