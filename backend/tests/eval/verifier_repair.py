"""Strong-verifier / repair action for the trace-policy experiment (B-track).

The original `escalate` action lets the strong model regenerate SQL from scratch. This
probe instead gives the strong model the weak draft plus its real execution feedback and
asks it to either KEEP the draft or return one corrected SELECT. It is the external-feedback
cascade studied by LEVER / CHESS / Self-Debug, and it tests whether the missing gain comes
from the action rather than from the router.

The script consumes an existing `bird_traces.jsonl` (weak draft + labels), makes one strong
call per record, re-executes the returned SQL on the real BIRD database, and writes a
per-record JSONL with cost/correctness so the policy can be re-evaluated offline.

Usage:
    python -m backend.tests.eval.verifier_repair \
        --data docs/evaluation/policy/bird_traces.jsonl \
        --bird-dir data/bird --model qwen4-max \
        --out docs/evaluation/policy/bird_verify.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Optional

from backend.tests.eval.adaptive_runner import CaseRuntime, DBRuntime
from backend.tests.eval.cases import EvalCase, load_bird_cases
from backend.tests.eval.metrics import wilson_interval

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_traces.jsonl"
DEFAULT_OUT = PROJECT_ROOT / "docs" / "evaluation" / "policy" / "bird_verify.jsonl"
DEFAULT_BIRD = PROJECT_ROOT / "data" / "bird"

SYSTEM_PROMPT = """You are a meticulous SQLite analyst.
You are given a QUESTION, a whitelisted SCHEMA, a CANDIDATE SQL written by a weaker model,
and the real execution result of that candidate.
Decide whether the candidate already answers the question correctly.

Rules:
- Aliases and column order may differ unless the question explicitly asks for an order.
- KEEP only when the candidate's result is exactly the answer the question asks for.
- Otherwise return one corrected SQLite SELECT query that answers the question.
- Never invent tables or columns outside the schema.

Reply format:
- If the candidate is correct, reply with exactly: KEEP
- Otherwise reply with one ```sql fenced code block and no prose."""


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _case_index(bird_dir: Path) -> dict[str, EvalCase]:
    cases = load_bird_cases(bird_dir, limit=None)
    index: dict[str, EvalCase] = {}
    for case in cases:
        index[str(case.id)] = case
    return index


def _result_preview(context, limit: int = 10) -> str:
    result = context.execution_result
    if result is None:
        error = context.last_error
        if error is None:
            return "ERROR: no result"
        return f"ERROR: {error.code.value} at {error.stage}: {error.message}"
    rows = result.rows[:limit]
    return (
        f"row_count={result.row_count}, truncated={result.truncated}, "
        f"columns={result.columns}\nrows={json.dumps(rows, ensure_ascii=False, default=str)}"
    )


def _build_prompt(record: dict, runtime: CaseRuntime, weak_result: str) -> str:
    return "\n\n".join(
        [
            f"QUESTION:\n{record['question']}",
            f"SCHEMA:\n{runtime.prompt_schema.to_prompt_text()}",
            f"CANDIDATE SQL:\n{record['initial']['sql']}",
            f"CANDIDATE EXECUTION:\n{weak_result}",
        ]
    )


_SQL_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_SELECT = re.compile(r"\b(?:WITH|SELECT)\b", re.IGNORECASE)


def _parse_reply(content: str) -> tuple[str, Optional[str]]:
    text = (content or "").strip()
    if not text:
        return "empty", None
    block = _SQL_BLOCK.search(text)
    if block:
        sql = block.group(1).strip()
        return ("keep" if sql.upper() == "KEEP" else "sql", sql or None)
    if text.upper().startswith("KEEP") and len(text) <= 20:
        return "keep", None
    match = _SELECT.search(text)
    if match:
        return "sql", text[match.start():].strip()
    return "unparsed", None


def _call_strong(client, model: str, prompt: str, max_tokens: int, thinking: bool = False) -> tuple[str, int, int, float]:
    last_error: Optional[Exception] = None
    for attempt in range(4):
        started = time.perf_counter()
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.0,
                max_tokens=max_tokens,
                extra_body={"enable_thinking": thinking},
            )
            latency_ms = (time.perf_counter() - started) * 1000.0
            content = response.choices[0].message.content or ""
            usage = response.usage
            return content, int(usage.prompt_tokens), int(usage.completion_tokens), latency_ms
        except Exception as exc:  # network/rate limit; retry with backoff
            last_error = exc
            time.sleep(2 ** attempt)
    raise RuntimeError(f"strong call failed after retries: {type(last_error).__name__}: {last_error}")


def run(args) -> None:
    from openai import OpenAI

    records = _load_jsonl(Path(args.data))
    if args.per_db:
        counts: Counter = Counter()
        selected = []
        for record in records:
            if counts[record["db_id"]] < args.per_db:
                selected.append(record)
                counts[record["db_id"]] += 1
        records = selected
    if args.limit:
        records = records[: args.limit]

    cases = _case_index(Path(args.bird_dir))
    missing = [record["case_id"] for record in records if str(record["case_id"]) not in cases]
    if missing:
        raise SystemExit(f"missing {len(missing)} cases in BIRD dir, e.g. {missing[:5]}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing: set[str] = set()
    mode = "w"
    if args.resume and out_path.exists():
        mode = "a"
        existing = {str(row["case_id"]) for row in _load_jsonl(out_path)}
        records = [record for record in records if str(record["case_id"]) not in existing]
        print(f"resume: {len(existing)} existing, {len(records)} remaining", flush=True)

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise SystemExit("OPENAI_API_KEY is required")
    client = OpenAI(
        api_key=api_key,
        base_url=os.environ.get("OPENAI_BASE_URL", "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"),
        timeout=args.request_timeout,
    )

    db_cache: dict[str, DBRuntime] = {}
    with out_path.open(mode, encoding="utf-8") as handle:
        for index, record in enumerate(records, 1):
            case = cases[str(record["case_id"])]
            key = str(case.db_path)
            if key not in db_cache:
                db_cache[key] = DBRuntime(case, max_rows=args.max_rows, timeout_s=args.timeout)
            runtime = CaseRuntime(case, db_cache[key], schema_linking=args.schema_linking, top_k=args.top_k)

            ctx = runtime.new_context()
            weak_attempt = runtime.verify(ctx, record["initial"]["sql"])
            weak_preview = _result_preview(ctx)
            prompt = _build_prompt(record, runtime, weak_preview)
            content, prompt_tokens, completion_tokens, latency_ms = _call_strong(
                client, args.model, prompt, args.max_tokens
            )
            decision, sql = _parse_reply(content)

            verify_valid = False
            verify_correct = False
            verify_error = None
            if decision == "keep":
                verify_valid = bool(weak_attempt.valid)
                verify_correct = bool(weak_attempt.correct)
            elif decision == "sql" and sql:
                ctx2 = runtime.new_context()
                attempt = runtime.verify(ctx2, sql)
                verify_valid = bool(attempt.valid)
                verify_correct = bool(attempt.correct)
                verify_error = attempt.error_code
            else:
                verify_error = decision

            used_sql = record["initial"]["sql"] if decision == "keep" else (sql or record["initial"]["sql"])
            correct = verify_correct if decision in {"keep", "sql"} else bool(record["initial"]["correct"])
            cost = (prompt_tokens + completion_tokens) * args.strong_ratio
            row = {
                "case_id": record["case_id"],
                "db_id": record["db_id"],
                "difficulty": record.get("difficulty"),
                "decision": decision,
                "content": content,
                "sql": used_sql,
                "valid": verify_valid,
                "correct": correct,
                "error": verify_error,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cost": cost,
                "latency_ms": round(latency_ms, 1),
                "weak_correct": bool(weak_attempt.correct),
                "strong_correct": bool(record["actions"].get("escalate", {}).get("correct", False)),
                "strong_cost": float(record["actions"].get("escalate", {}).get("cost", 0.0) or 0.0),
                "observation_cost": float(record.get("observation_cost", record["initial"]["tokens"])),
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            print(
                f"[{index}/{len(records)}] {record['db_id']}/{record['case_id']} "
                f"decision={decision} correct={correct} weak={weak_attempt.correct} "
                f"strong={row['strong_correct']} cost={cost:.0f}",
                flush=True,
            )

    rows = _load_jsonl(out_path)
    n = len(rows)
    if n:
        weak = sum(bool(row["weak_correct"]) for row in rows)
        strong = sum(bool(row["strong_correct"]) for row in rows)
        verify = sum(bool(row["correct"]) for row in rows)
        oracle = sum(bool(row["weak_correct"]) or bool(row["strong_correct"]) for row in rows)
        decisions = Counter(row["decision"] for row in rows)
        changed = sum(row["decision"] == "sql" for row in rows)
        print("\n=== summary ===")
        for name, correct, cost in (
            ("weak", weak, mean(float(row["observation_cost"]) for row in rows)),
            ("strong", strong, mean(float(row["strong_cost"]) for row in rows)),
            ("verify_repair", verify, mean(float(row["cost"]) + float(row["observation_cost"]) for row in rows)),
            ("oracle", oracle, None),
        ):
            low, high = wilson_interval(correct, n)
            print(f"{name:14s} {correct}/{n} acc={correct/n:.3f} ci=[{low:.3f},{high:.3f}] cost={cost}")
        print("decisions", dict(decisions), "changed", changed)
        # conditional accuracy of the verifier's KEEP/CHANGE choices
        for decision in ("keep", "sql"):
            group = [row for row in rows if row["decision"] == decision]
            if group:
                print(
                    f"{decision:5s} n={len(group)} weak_acc={mean(bool(r['weak_correct']) for r in group):.3f} "
                    f"final_acc={mean(bool(r['correct']) for r in group):.3f}"
                )
        pairs = [(bool(row["weak_correct"]), bool(row["strong_correct"]), bool(row["correct"])) for row in rows]
        print("weak/strong disagree", sum(a != b for a, b, _ in pairs), "verify fixes", sum((not a) and c for a, b, c in pairs))


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Strong verifier/repair probe")
    parser.add_argument("--data", default=str(DEFAULT_DATA))
    parser.add_argument("--bird-dir", default=str(DEFAULT_BIRD))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--model", default="qwen4-max")
    parser.add_argument("--strong-ratio", type=float, default=10.0)
    parser.add_argument("--schema-linking", action="store_true")
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--max-rows", type=int, default=1000)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--request-timeout", type=float, default=60.0)
    parser.add_argument("--max-tokens", type=int, default=768)
    parser.add_argument("--per-db", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    run(args)


if __name__ == "__main__":
    main()