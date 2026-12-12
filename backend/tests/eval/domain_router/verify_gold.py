"""Verify every gold SQL executes on the frozen demo database.

Usage: PYTHONIOENCODING=utf-8 python -m backend.tests.eval.domain_router.verify_gold
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from backend.tests.eval.domain_router.questions import QUESTIONS

PROJECT_ROOT = Path(__file__).resolve().parents[4]
DB_PATH = PROJECT_ROOT / "data" / "dev_fixture.db"
OUT = PROJECT_ROOT / "data" / "runtime" / "router_gold_results.jsonl"


def main() -> None:
    ids = [q["id"] for q in QUESTIONS]
    assert len(ids) == len(set(ids)), "duplicate ids"
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    errors = []
    empties = []
    for q in QUESTIONS:
        try:
            cursor = conn.execute(q["gold_sql"])
            columns = [d[0] for d in cursor.description]
            rows = [dict(row) for row in cursor.fetchall()]
        except Exception as exc:  # noqa: BLE001 - report every broken gold SQL
            errors.append((q["id"], str(exc)))
            print(f"ERROR {q['id']}: {exc}")
            continue
        if not rows:
            empties.append(q["id"])
        rows_out.append({"id": q["id"], "template": q["template"], "question": q["question"],
                         "columns": columns, "rows": rows, "order_sensitive": q["order_sensitive"]})
        preview = rows[0] if rows else None
        print(f"{q['id']:7s} {q['template']:4s} rows={len(rows):2d} cols={len(columns)} {preview}")
    conn.close()
    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows_out), encoding="utf-8")
    print(f"\ntotal={len(QUESTIONS)} errors={len(errors)} empty={empties}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
