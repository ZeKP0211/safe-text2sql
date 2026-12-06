"""Shape-guided strong retry (B-track v2).

The strong draft is executed first; deterministic shape checks flag intent/result
mismatches (e.g. "how many" but 57 rows). The strong model then sees the concrete
violations and may KEEP the draft or return a corrected SQL. Unlike a generic verifier,
the feedback is external and specific, which is the setting where self-repair is
expected to help (Huang et al. 2024; CHESS unit tests; LEVER execution feedback).

This probe is evaluated on strong outputs that triggered at least one shape check. It
reports fixes, breaks and cost so the caller can decide whether to add the action.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Optional

from backend.tests.eval.adaptive_runner import CaseRuntime, DBRuntime
from backend.tests.eval.cases import EvalCase, load_bird_cases
from backend.tests.eval.execution_shape import extract_shape_features
from backend.tests.eval.verifier_repair import _call_strong, _parse_reply

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_THINK = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_think.jsonl"
DEFAULT_OUT = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_shape_retry.jsonl"
DEFAULT_BIRD = PROJECT_ROOT / "data" / "bird"

SYSTEM_PROMPT = """You are a senior SQLite analyst reviewing a strong model's draft.
A deterministic checker flagged possible shape mismatches between the question and the
executed result. The checks can be false positives (for example, "top" may mean the
maximum value rather than a LIMIT). Decide whether the draft already answers the question.

Rules:
- If the draft is correct, reply with exactly: KEEP
- Otherwise reply with one corrected SQLite SELECT query in a ```sql code block.
- Never invent tables or columns outside the schema."""


def _violations(features: dict[str, float]) -> list[str]:
    rows = int(features.get("shape_res_rows", 0))
    cols = int(features.get("shape_res_cols", 0))
    messages = []
    labels = {
        "howmany": "the question asks how many / number of",
        "avg": "the question asks for an average",
        "sum": "the question asks for a total / sum",
        "max": "the question asks for the highest / maximum value",
        "min": "the question asks for the lowest / minimum value",
        "list": "the question asks to list / which entities",
        "topn": "the question asks for a top-N list",
        "yesno": "the question asks a yes/no question",
        "year": "the question refers to a year",
        "pct": "the question asks for a percentage / ratio",
        "group": "the question asks for a value per group",
        "order": "the question asks for an ordered result",
        "limit": "the question asks for a limited top-N result",
        "compare": "the question asks for a comparison",
        "setop": "the question asks for a set operation",
        "agg": "the question asks for an aggregate",
        "distinct_dup": "the SQL uses DISTINCT but the result still has duplicates",
        "limit_short": "the SQL uses LIMIT but the result is empty",
        "group_agg": "the SQL groups rows without an aggregate",
        "no_group_multi": "the SQL aggregates without GROUP BY but returns many rows",
    }
    for key, message in labels.items():
        if features.get(f"shape_m_{key}"):
            messages.append(message)
    if features.get("shape_empty"):
        messages.append("the result is empty")
    if not messages:
        return []
    return [f"result shape: {rows} rows x {cols} columns"] + messages


def run(args) -> None:
    from openai import OpenAI

    think = {str(row["case_id"]): row for row in (json.loads(line) for line in Path(args.think).read_text(encoding="utf-8").splitlines() if line.strip())}
    questions = {}
    for line in Path(args.data).read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            questions[str(record["case_id"])] = record.get("question", "")
    cases: dict[str, EvalCase] = {str(case.id): case for case in load_bird_cases(Path(args.bird_dir), limit=None)}

    candidates = []
    db_cache: dict[str, DBRuntime] = {}
    for case_id, row in think.items():
        case = cases.get(case_id)
        if case is None:
            continue
        key = str(case.db_path)
        if key not in db_cache:
            db_cache[key] = DBRuntime(case, max_rows=args.max_rows, timeout_s=args.timeout)
        runtime = CaseRuntime(case, db_cache[key], schema_linking=args.schema_linking, top_k=args.top_k)
        context = runtime.new_context()
        attempt = runtime.verify(context, row["sql"] or "")
        features = extract_shape_features(case.question, row["sql"] or "", context.execution_result)
        violations = _violations(features)
        if not violations:
            continue
        if args.wrong_only and row["correct"]:
            continue
        candidates.append((row, case, runtime, context, violations, attempt))

    if args.limit:
        # deterministic stratified order: wrong first, then correct
        candidates.sort(key=lambda item: (item[0]["correct"], item[0]["case_id"]))
        candidates = candidates[: args.limit]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done: set[str] = set()
    mode = "w"
    if args.resume and out_path.exists():
        mode = "a"
        done = {str(json.loads(line)["case_id"]) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()}
        candidates = [item for item in candidates if str(item[0]["case_id"]) not in done]
        print(f"resume: {len(done)} existing, {len(candidates)} remaining", flush=True)

    if not os.getenv("OPENAI_API_KEY", "").strip():
        raise SystemExit("OPENAI_API_KEY is required")
    client = OpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url=os.environ.get("OPENAI_BASE_URL", "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"),
        timeout=args.request_timeout,
    )

    with out_path.open(mode, encoding="utf-8") as handle:
        for index, (row, case, runtime, context, violations, original) in enumerate(candidates, 1):
            result = context.execution_result
            preview = (
                f"row_count={result.row_count}, columns={result.columns}\n"
                f"rows={json.dumps(result.rows[:10], ensure_ascii=False, default=str)}"
                if result is not None else f"ERROR: {context.last_error.code.value if context.last_error else 'no result'}"
            )
            prompt = "\n\n".join([
                f"QUESTION:\n{questions.get(str(row['case_id']), case.question)}",
                f"SCHEMA:\n{runtime.prompt_schema.to_prompt_text()}",
                f"DRAFT SQL:\n{row['sql']}",
                f"DRAFT EXECUTION:\n{preview}",
                "CHECKER WARNINGS:\n" + "\n".join(f"- {message}" for message in violations),
            ])
            content, prompt_tokens, completion_tokens, latency_ms = _call_strong(
                client, args.model, prompt, args.max_tokens, thinking=args.thinking
            )
            decision, sql = _parse_reply(content)
            verify_correct = False
            verify_valid = False
            error = None
            if decision == "keep":
                verify_correct = bool(original.correct)
                verify_valid = bool(original.valid)
            elif decision == "sql" and sql:
                context2 = runtime.new_context()
                attempt = runtime.verify(context2, sql)
                verify_correct = bool(attempt.correct)
                verify_valid = bool(attempt.valid)
                error = attempt.error_code
            else:
                error = decision
            correct = verify_correct if decision in {"keep", "sql"} else bool(original.correct)
            record = {
                "case_id": row["case_id"],
                "db_id": row["db_id"],
                "decision": decision,
                "violations": violations,
                "content": content,
                "sql": row["sql"] if decision == "keep" else (sql or row["sql"]),
                "correct": correct,
                "valid": verify_valid,
                "error": error,
                "original_correct": bool(original.correct),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cost": (prompt_tokens + completion_tokens) * args.strong_ratio,
                "latency_ms": round(latency_ms, 1),
            }
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            print(
                f"[{index}/{len(candidates)}] {row['db_id']}/{row['case_id']} decision={decision} "
                f"original={original.correct} retry={correct} cost={record['cost']:.0f}",
                flush=True,
            )

    rows = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if rows:
        original = sum(row["original_correct"] for row in rows)
        retry = sum(row["correct"] for row in rows)
        fixes = sum((not row["original_correct"]) and row["correct"] for row in rows)
        breaks = sum(row["original_correct"] and not row["correct"] for row in rows)
        print("\n=== shape retry ===")
        print(f"n={len(rows)} original={original} retry={retry} fixes={fixes} breaks={breaks} "
              f"avg_cost={mean(row['cost'] for row in rows):.0f}")
        print("decisions", dict(Counter(row["decision"] for row in rows)))


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Shape-guided strong retry")
    parser.add_argument("--data", default=str(PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_traces.jsonl"))
    parser.add_argument("--think", default=str(DEFAULT_THINK))
    parser.add_argument("--bird-dir", default=str(DEFAULT_BIRD))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--model", default="qwen4-max")
    parser.add_argument("--strong-ratio", type=float, default=10.0)
    parser.add_argument("--schema-linking", action="store_true", default=True)
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--max-rows", type=int, default=1000)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--request-timeout", type=float, default=60.0)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--thinking", action="store_true", default=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--wrong-only", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    run(args)


if __name__ == "__main__":
    main()