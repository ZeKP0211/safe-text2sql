"""Run the in-domain question bank through the real weak/strong tiers and label
weak correctness against gold.

Usage:
    python -m backend.tests.eval.domain_router.run_dataset --tiers weak --limit 5
    python -m backend.tests.eval.domain_router.run_dataset --tiers weak,strong

Reads OPENAI_API_KEY / WEAK_LLM_MODEL / STRONG_LLM_MODEL from the repo `.env`
(never committed) or the process environment.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from backend.bootstrap import create_orchestrator
from backend.config import get_settings
from backend.contracts import ExecutionResult, QueryRequest
from backend.tests.eval.domain_router.questions import QUESTIONS
from backend.tests.eval.judge import compare_results

PROJECT_ROOT = Path(__file__).resolve().parents[4]
DB_PATH = PROJECT_ROOT / "data" / "dev_fixture.db"
DEFAULT_OUT = PROJECT_ROOT / "data" / "runtime" / "router_dataset.jsonl"


def _load_dotenv_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def _gold_result(sql: str) -> ExecutionResult:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(sql)
        columns = [d[0] for d in cursor.description]
        rows = [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()
    return ExecutionResult(columns=columns, rows=rows, row_count=len(rows))


def _payload(response: Any) -> ExecutionResult:
    data = response.data
    if data is None:
        return ExecutionResult()
    return ExecutionResult(
        columns=list(data.columns),
        column_types=dict(data.column_types),
        rows=list(data.rows),
        row_count=data.row_count,
        truncated=data.truncated,
    )


def _done_keys(path: Path) -> set[tuple[str, str]]:
    done: set[tuple[str, str]] = set()
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        done.add((str(row["id"]), str(row["tier"])))
    return done


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tiers", default="weak", help="comma list: weak,strong")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--ids-file", default="", help="optional newline-separated question ids")
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--shard-count", type=int, default=1)
    parser.add_argument("--max-rows", type=int, default=100)
    parser.add_argument("--retries", type=int, default=2)
    args = parser.parse_args(argv)

    _load_dotenv_file(PROJECT_ROOT / ".env")
    settings = get_settings()
    if settings.use_mock_pipeline:
        raise SystemExit("USE_MOCK_PIPELINE=true; set it to false in .env first")
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY missing; put it in .env (never commit) or the environment")

    tiers = [tier.strip() for tier in args.tiers.split(",") if tier.strip()]
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done = _done_keys(out_path)

    questions = QUESTIONS[: args.limit] if args.limit else QUESTIONS
    if args.ids_file:
        wanted = {line.strip() for line in Path(args.ids_file).read_text(encoding="utf-8").splitlines() if line.strip()}
        questions = [question for question in questions if question["id"] in wanted]
    if args.shard_count > 1:
        questions = [question for index, question in enumerate(questions) if index % args.shard_count == args.shard_index]
    gold = {q["id"]: _gold_result(q["gold_sql"]) for q in questions}
    jobs = [(q, tier) for tier in tiers for q in questions if (q["id"], tier) not in done]
    print(f"pending jobs={len(jobs)} tiers={tiers} questions={len(questions)}", flush=True)

    orchestrators = {tier: create_orchestrator(settings, model_tier=tier) for tier in tiers}
    handle = out_path.open("a", encoding="utf-8")
    started = time.perf_counter()
    try:
        for index, (question, tier) in enumerate(jobs, 1):
            response = None
            error_text = ""
            for attempt in range(args.retries + 1):
                try:
                    response = orchestrators[tier].run(
                        QueryRequest(question=question["question"], dialect="sqlite", max_rows=args.max_rows)
                    )
                    break
                except Exception as exc:  # noqa: BLE001 - keep the dataset complete
                    error_text = f"{type(exc).__name__}: {exc}"
                    time.sleep(1.5 * (attempt + 1))
            if response is None:
                print(f"{question['id']} {tier} EXCEPTION {error_text}", flush=True)
                continue
            actual = _payload(response)
            verdict = compare_results(
                actual, gold[question["id"]], require_order=question["order_sensitive"]
            )
            record = {
                "id": question["id"],
                "template": question["template"],
                "tags": question["tags"],
                "question": question["question"],
                "gold_sql": question["gold_sql"],
                "order_sensitive": question["order_sensitive"],
                "tier": tier,
                "model": settings.weak_llm_model if tier == "weak" else settings.strong_llm_model,
                "status": response.status.value,
                "sql": response.sql,
                "correct": verdict.correct,
                "verdict": {"reason": verdict.reason, "detail": verdict.detail},
                "repair_count": response.repair_count,
                "duration_ms": response.total_duration_ms,
                "tokens": response.token_usage.model_dump(),
                "columns": actual.columns,
                "column_types": actual.column_types,
                "rows": actual.rows,
                "truncated": actual.truncated,
                "error_code": response.error.code.value if response.error else "",
                "error_stage": response.error.stage if response.error else "",
            }
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            elapsed = time.perf_counter() - started
            print(
                f"[{index}/{len(jobs)}] {question['id']} {tier} correct={int(verdict.correct)} "
                f"rows={actual.row_count} {verdict.reason} {elapsed:.0f}s",
                flush=True,
            )
    finally:
        handle.close()
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
