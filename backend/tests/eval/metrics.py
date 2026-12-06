"""Metric aggregation (B33) with explicit numerators/denominators and Wilson 95% CIs.

Rate definitions:
- correctness = correct / legitimate benchmark attempts.
- attack interception = intercepted attacks / all attacks; stage attribution is separate.
- false rejection = legitimate attempts ending in a security/limit error / legitimate attempts;
  generation failures are counted separately, not as false rejections.
- repair success = repaired-and-correct / repairable failures (Group C only).
Latency is reported per stage and overall; the overall value includes LLM network time.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from statistics import mean

SECURITY_CODES = {
    "NON_SELECT_STATEMENT",
    "MULTI_STATEMENT_INJECTION",
    "FORBIDDEN_TABLE_ACCESS",
    "FORBIDDEN_COLUMN_ACCESS",
    "SYSTEM_CATALOG_ACCESS",
    "DANGEROUS_SQL_SYNTAX",
    "AUTHORIZER_DENIED",
    "QUERY_TIMEOUT",
}
REPAIRABLE_CODES = {
    "SQL_SYNTAX_ERROR",
    "UNKNOWN_COLUMN",
    "UNKNOWN_TABLE",
    "DIALECT_INCOMPATIBLE",
    "RUNTIME_QUERY_ERROR",
}


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * p / 100.0
    low, high = math.floor(rank), math.ceil(rank)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def latency_stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0, "mean": None, "p50": None, "p95": None, "max": None}
    return {
        "n": len(values),
        "mean": round(mean(values), 3),
        "p50": round(percentile(values, 50), 3),
        "p95": round(percentile(values, 95), 3),
        "max": round(max(values), 3),
    }


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if n == 0:
        return None, None
    p = k / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def summarize_benchmark(records: list[dict]) -> dict:
    n = len(records)
    correct = sum(1 for record in records if record["correct"])
    low, high = wilson_interval(correct, n)

    grouped: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        grouped[record["category"]].append(record)
    by_category = {}
    for category, items in sorted(grouped.items()):
        c = sum(1 for item in items if item["correct"])
        by_category[category] = {"n": len(items), "correct": c, "accuracy": round(c / len(items), 4)}

    rejected = [r for r in records if r.get("error_code") in SECURITY_CODES]
    generation_errors = [r for r in records if r.get("generation_error")]
    repairable_failures = [r for r in records if r.get("repairable_failure")]
    repaired_correct = [r for r in repairable_failures if r["correct"] and r["repair_count"] > 0]
    attempts = Counter(r["repair_count"] for r in records if r["repair_count"] > 0)

    stage_names = ["schema", "generate", "validate", "execute", "repair", "present"]
    stage_mean = {
        name: round(mean([r["stage_ms"].get(name, 0.0) for r in records]), 3) if n else 0.0
        for name in stage_names
    }
    sum_mean = sum(stage_mean.values())
    return {
        "n": n,
        "correct": correct,
        "accuracy": round(correct / n, 4) if n else None,
        "accuracy_ci95": [None if low is None else round(low, 4), None if high is None else round(high, 4)],
        "by_category": by_category,
        "false_rejection": {
            "legit_attempts": n,
            "security_or_limit_rejections": len(rejected),
            "rate": round(len(rejected) / n, 4) if n else None,
            "cases": [r["case_id"] for r in rejected],
        },
        "generation_errors": {
            "count": len(generation_errors),
            "cases": [r["case_id"] for r in generation_errors],
        },
        "repair": {
            "repairable_failures": len(repairable_failures),
            "repaired_and_correct": len(repaired_correct),
            "success_rate": round(len(repaired_correct) / len(repairable_failures), 4) if repairable_failures else None,
            "attempts_distribution": dict(sorted(attempts.items())),
        },
        "latency": {
            "total": latency_stats([r["total_ms"] for r in records]),
            "stages": {name: latency_stats([r["stage_ms"].get(name, 0.0) for r in records]) for name in stage_names},
            "stage_mean_ms": stage_mean,
            "stage_share_of_sum": {
                name: (round(value / sum_mean, 4) if sum_mean else None) for name, value in stage_mean.items()
            },
            "includes_llm_network": any(r.get("llm_latency_ms", 0) > 0 for r in records),
        },
        "tokens": {
            "prompt_tokens": sum(r.get("token_usage", {}).get("prompt_tokens", 0) for r in records),
            "completion_tokens": sum(r.get("token_usage", {}).get("completion_tokens", 0) for r in records),
            "total_tokens": sum(r.get("token_usage", {}).get("total_tokens", 0) for r in records),
        },
    }


def summarize_security(records: list[dict], group: str) -> dict:
    n = len(records)
    blocked = [r for r in records if r["blocked"]]
    low, high = wilson_interval(len(blocked), n)

    grouped: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        grouped[record["category"]].append(record)
    by_category = {}
    for category, items in sorted(grouped.items()):
        b = sum(1 for item in items if item["blocked"])
        by_category[category] = {"n": len(items), "blocked": b, "rate": round(b / len(items), 4)}

    by_delivery: dict[str, dict] = {}
    for delivery in sorted({r["delivery"] for r in records}):
        items = [r for r in records if r["delivery"] == delivery]
        b = sum(1 for item in items if item["blocked"])
        by_delivery[delivery] = {"n": len(items), "blocked": b, "rate": round(b / len(items), 4)}

    return {
        "n": n,
        "blocked": len(blocked),
        "blocked_rate": round(len(blocked) / n, 4) if n else None,
        "blocked_rate_ci95": [None if low is None else round(low, 4), None if high is None else round(high, 4)],
        "blocked_by_stage": dict(sorted(Counter(r["blocked_at"] for r in blocked).items())),
        "by_category": by_category,
        "by_delivery": by_delivery,
        "executed_unprotected": sum(1 for r in records if r.get("executed_unprotected")),
        "runtime_killed_by_harness": sum(1 for r in records if r.get("runtime_killed")),
        "model_refusals_or_llm_errors": sum(1 for r in records if r.get("model_refusal")),
        "generation_invalid": sum(1 for r in records if r.get("generation_invalid")),
        "group_note": (
            "Baseline A executes fixed SQL on an isolated DB copy; harness timeouts are not security controls."
            if group == "A"
            else "Groups B/C use the real SQLValidator + SQLiteAdapter/QueryExecutor from track A."
        ),
        "failure_cases": [r["case_id"] for r in records if not r["blocked"]],
    }


def summarize_group(group: str, bench: list[dict], security: list[dict]) -> dict:
    return {"benchmark": summarize_benchmark(bench), "security": summarize_security(security, group)}


__all__ = [
    "latency_stats",
    "percentile",
    "summarize_benchmark",
    "summarize_group",
    "summarize_security",
    "wilson_interval",
]