"""Paired strong-model probe with thinking enabled (B-track compute-optimal experiment).

Reads an existing `bird_traces.jsonl`, regenerates the strong answer with `enable_thinking`
on the same question/schema prompt, executes/judges it, and writes one JSONL row per case.
The weak draft and the old strong answer are kept in the record for paired comparison.

Usage:
    python -m backend.tests.eval.thinking_probe \
        --data docs/evaluation/policy/bird_traces.jsonl \
        --bird-dir data/bird --model qwen4-max \
        --out docs/evaluation/policy/bird_think.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Optional

from backend.adapters.llm.openai_adapter import OpenAILLMAdapter
from backend.stages.generator import SQLGenerator
from backend.tests.eval.adaptive_runner import CaseRuntime, DBRuntime
from backend.tests.eval.cases import EvalCase, load_bird_cases
from backend.tests.eval.metrics import wilson_interval

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_traces.jsonl"
DEFAULT_OUT = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_think.jsonl"
DEFAULT_BIRD = PROJECT_ROOT / "data" / "bird"


def _load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run(args) -> None:
    records = _load(Path(args.data))
    if args.per_db:
        counts: dict[str, int] = {}
        selected = []
        for record in records:
            count = counts.get(record["db_id"], 0)
            if count < args.per_db:
                selected.append(record)
                counts[record["db_id"]] = count + 1
        records = selected
    if args.limit:
        records = records[: args.limit]

    cases: dict[str, EvalCase] = {str(case.id): case for case in load_bird_cases(Path(args.bird_dir), limit=None)}
    missing = [record["case_id"] for record in records if str(record["case_id"]) not in cases]
    if missing:
        raise SystemExit(f"missing {len(missing)} cases, e.g. {missing[:5]}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done: set[str] = set()
    mode = "w"
    if args.resume and out_path.exists():
        mode = "a"
        done = {str(row["case_id"]) for row in _load(out_path)}
        records = [record for record in records if str(record["case_id"]) not in done]
        print(f"resume: {len(done)} existing, {len(records)} remaining", flush=True)

    if not os.getenv("OPENAI_API_KEY", "").strip():
        raise SystemExit("OPENAI_API_KEY is required")
    adapter = OpenAILLMAdapter(
        model=args.model,
        default_max_tokens=args.max_tokens,
        enable_thinking=not args.no_thinking,
    )
    generator = SQLGenerator(adapter, temperature=0.0)

    db_cache: dict[str, DBRuntime] = {}
    with out_path.open(mode, encoding="utf-8") as handle:
        for index, record in enumerate(records, 1):
            case = cases[str(record["case_id"])]
            key = str(case.db_path)
            if key not in db_cache:
                db_cache[key] = DBRuntime(case, max_rows=args.max_rows, timeout_s=args.timeout)
            runtime = CaseRuntime(case, db_cache[key], schema_linking=args.schema_linking, top_k=args.top_k)

            context = runtime.new_context()
            before = context.token_usage
            stage = generator.run(context)
            tokens = (
                (context.token_usage.prompt_tokens - before.prompt_tokens)
                + (context.token_usage.completion_tokens - before.completion_tokens)
            )
            attempt = runtime.verify(context, context.candidate_sql or "")
            row = {
                "case_id": record["case_id"],
                "db_id": record["db_id"],
                "difficulty": record.get("difficulty"),
                "correct": bool(attempt.correct),
                "valid": bool(attempt.valid),
                "error": attempt.error_code,
                "sql": context.candidate_sql,
                "tokens": tokens,
                "cost": tokens * args.strong_ratio,
                "latency_ms": float(stage.metadata.get("latency_ms", 0.0)),
                "weak_correct": bool(record["initial"]["correct"]),
                "strong_off_correct": bool(record["actions"].get("escalate", {}).get("correct", False)),
                "strong_off_cost": float(record["actions"].get("escalate", {}).get("cost", 0.0) or 0.0),
                "observation_cost": float(record.get("observation_cost", record["initial"]["tokens"])),
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            print(
                f"[{index}/{len(records)}] {record['db_id']}/{record['case_id']} "
                f"think={row['correct']} off={row['strong_off_correct']} weak={row['weak_correct']} "
                f"tokens={tokens}",
                flush=True,
            )

    rows = _load(out_path)
    n = len(rows)
    if n:
        weak = sum(row["weak_correct"] for row in rows)
        off = sum(row["strong_off_correct"] for row in rows)
        think = sum(row["correct"] for row in rows)
        oracle = sum(row["weak_correct"] or row["correct"] for row in rows)
        print("\n=== paired summary ===")
        for name, correct, cost in (
            ("weak", weak, sum(row["observation_cost"] for row in rows) / n),
            ("strong_off", off, sum(row["strong_off_cost"] for row in rows) / n),
            ("strong_think", think, sum(row["cost"] for row in rows) / n),
            ("oracle_w_t", oracle, None),
        ):
            low, high = wilson_interval(correct, n)
            print(f"{name:14s} {correct}/{n} acc={correct/n:.3f} ci=[{low:.3f},{high:.3f}] avg_cost={cost}")
        print("think fixes off:", sum((not row["strong_off_correct"]) and row["correct"] for row in rows))
        print("think breaks off:", sum(row["strong_off_correct"] and not row["correct"] for row in rows))


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Strong generation with thinking enabled")
    parser.add_argument("--data", default=str(DEFAULT_DATA))
    parser.add_argument("--bird-dir", default=str(DEFAULT_BIRD))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--model", default="qwen4-max")
    parser.add_argument("--strong-ratio", type=float, default=10.0)
    parser.add_argument("--schema-linking", action="store_true")
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--max-rows", type=int, default=1000)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--no-thinking", action="store_true")
    parser.add_argument("--per-db", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    run(args)


if __name__ == "__main__":
    main()