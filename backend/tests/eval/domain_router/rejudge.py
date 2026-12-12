"""Re-judge stored responses against the current gold SQL (no model calls).

Run after any gold/question calibration:
    python -m backend.tests.eval.domain_router.rejudge
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from backend.contracts import ExecutionResult
from backend.tests.eval.domain_router.questions import QUESTIONS
from backend.tests.eval.judge import compare_results

PROJECT_ROOT = Path(__file__).resolve().parents[4]
DB_PATH = PROJECT_ROOT / "data" / "dev_fixture.db"
DEFAULT_DATA = PROJECT_ROOT / "data" / "runtime" / "router_dataset.jsonl"


def _gold(question: dict) -> ExecutionResult:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(question["gold_sql"])
        columns = [d[0] for d in cursor.description]
        rows = [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()
    return ExecutionResult(columns=columns, rows=rows, row_count=len(rows))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=str(DEFAULT_DATA))
    args = parser.parse_args(argv)
    path = Path(args.data)
    questions = {q["id"]: q for q in QUESTIONS}
    gold = {qid: _gold(q) for qid, q in questions.items()}

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    changes = []
    for row in rows:
        question = questions[row["id"]]
        actual = ExecutionResult(
            columns=list(row.get("columns") or []),
            column_types=dict(row.get("column_types") or {}),
            rows=list(row.get("rows") or []),
            row_count=len(row.get("rows") or []),
            truncated=bool(row.get("truncated")),
        )
        verdict = compare_results(actual, gold[row["id"]], require_order=question["order_sensitive"])
        if bool(row.get("correct")) != verdict.correct:
            changes.append((row["tier"], row["id"], row.get("correct"), verdict.correct,
                            row["verdict"]["reason"], verdict.reason))
        row["correct"] = verdict.correct
        row["verdict"] = {"reason": verdict.reason, "detail": verdict.detail}
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")

    weak = [row for row in rows if row["tier"] == "weak"]
    strong = [row for row in rows if row["tier"] == "strong"]
    print(f"weak {sum(row['correct'] for row in weak)}/{len(weak)}  "
          f"strong {sum(row['correct'] for row in strong)}/{len(strong)}")
    print(f"label changes: {len(changes)}")
    for tier, qid, old, new, old_reason, new_reason in changes:
        print(f"  {tier:6s} {qid:6s} {old} -> {new}  ({old_reason or 'correct'} -> {new_reason or 'correct'})")


if __name__ == "__main__":
    main()
