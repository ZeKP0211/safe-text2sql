"""Case loaders for efficiency experiments.

Supports:
- the course e-commerce benchmark (`benchmark.json` + `schema_policy.yaml`);
- BIRD dev (`dev.json` + `dev_databases/<db_id>/<db_id>.sqlite`).

BIRD policies are derived from the SQLite file itself (all user tables/columns); the
efficiency experiment does not need the course's sensitive-table whitelist.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from backend.config import SchemaPolicy, load_schema_policy
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)

_LIMIT_RE = re.compile(r"\blimit\b", re.IGNORECASE)


@dataclass(frozen=True)
class EvalCase:
    id: str
    question: str
    gold_sql: str
    db_path: Path
    policy: SchemaPolicy
    order_sensitive: bool = False
    category: str = ""
    difficulty: str = ""


def load_ecommerce_cases(
    benchmark_path: Path,
    *,
    db_path: Path = DEFAULT_BENCHMARK_DB_PATH,
    policy_path: Path = DEFAULT_BENCHMARK_POLICY_PATH,
    limit: Optional[int] = None,
) -> list[EvalCase]:
    policy = load_schema_policy(policy_path)
    cases = json.loads(Path(benchmark_path).read_text(encoding="utf-8"))["cases"]
    loaded = [
        EvalCase(
            id=case["id"],
            question=case["question"],
            gold_sql=case["gold_sql"],
            db_path=Path(db_path).resolve(),
            policy=policy,
            order_sensitive=bool(case.get("order_sensitive")),
            category=case.get("category", ""),
        )
        for case in cases
    ]
    return loaded[:limit] if limit is not None else loaded


def _find_bird_files(root: Path) -> tuple[Path, list[Path]]:
    json_candidates = [
        root / "dev.json",
        root / "dev_20240627" / "dev.json",
        *sorted(root.glob("*/dev.json")),
    ]
    json_path = next((path for path in json_candidates if path.exists()), None)
    if json_path is None:
        raise FileNotFoundError(f"BIRD dev.json not found under {root}")
    db_roots = [
        root / "dev_databases",
        root / "dev_20240627" / "dev_databases",
        json_path.parent / "dev_databases",
        root,
    ]
    return json_path, [path for path in db_roots if path.exists()]


def _find_db(db_id: str, db_roots: Iterable[Path]) -> Optional[Path]:
    for db_root in db_roots:
        for candidate in (db_root / db_id / f"{db_id}.sqlite", db_root / f"{db_id}.sqlite"):
            if candidate.exists():
                return candidate.resolve()
    return None


def derive_policy(db_path: Path, *, db_id: str, max_rows: int = 100, timeout_s: float = 5.0) -> SchemaPolicy:
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        columns: dict[str, list[str]] = {}
        for table in tables:
            safe = table.replace("'", "''")
            columns[table] = [str(row[1]) for row in connection.execute(f"PRAGMA table_info('{safe}')")]
    finally:
        connection.close()
    return SchemaPolicy(
        dialect="sqlite",
        database_name=db_id,
        allowed_tables=tables,
        allowed_columns=columns,
        forbidden_tables=[],
        forbidden_columns={},
        limits={"max_rows": max_rows, "query_timeout_seconds": timeout_s, "max_repair_attempts": 1},
    )


def _stratified_subset(cases: list[EvalCase], limit: int) -> list[EvalCase]:
    if limit >= len(cases):
        return cases
    groups: dict[str, list[EvalCase]] = {}
    for case in cases:
        groups.setdefault(case.difficulty or "unknown", []).append(case)
    ordered: list[EvalCase] = []
    indexes = {key: 0 for key in groups}
    keys = sorted(groups)
    while len(ordered) < limit:
        progressed = False
        for key in keys:
            index = indexes[key]
            if index < len(groups[key]):
                ordered.append(groups[key][index])
                indexes[key] += 1
                progressed = True
                if len(ordered) >= limit:
                    break
        if not progressed:
            break
    return ordered


def load_bird_cases(
    root: Path,
    *,
    limit: Optional[int] = None,
    difficulties: Optional[set[str]] = None,
    db_ids: Optional[set[str]] = None,
) -> list[EvalCase]:
    root = Path(root)
    json_path, db_roots = _find_bird_files(root)
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("data") or raw.get("cases") or []
    policy_cache: dict[str, tuple[Path, SchemaPolicy]] = {}
    cases: list[EvalCase] = []
    missing: list[str] = []

    for index, item in enumerate(raw):
        db_id = str(item.get("db_id") or item.get("database") or "").strip()
        if not db_id:
            continue
        if db_ids and db_id not in db_ids:
            continue
        difficulty = str(item.get("difficulty") or "").lower()
        if difficulties and difficulty not in difficulties:
            continue
        if db_id not in policy_cache:
            db_path = _find_db(db_id, db_roots)
            if db_path is None:
                missing.append(db_id)
                continue
            policy_cache[db_id] = (db_path, derive_policy(db_path, db_id=db_id))
        db_path, policy = policy_cache[db_id]
        question = str(item.get("question") or "").strip()
        evidence = str(item.get("evidence") or "").strip()
        prompt_question = f"{question}\n\nEvidence: {evidence}" if evidence else question
        gold_sql = str(item.get("SQL") or item.get("sql") or "").strip()
        if not gold_sql:
            continue
        cases.append(
            EvalCase(
                id=str(item.get("question_id") or item.get("id") or f"BIRD-{index:04d}"),
                question=prompt_question,
                gold_sql=gold_sql,
                db_path=db_path,
                policy=policy,
                order_sensitive=bool(_LIMIT_RE.search(gold_sql)),
                category=difficulty or "bird",
                difficulty=difficulty,
            )
        )
    if missing:
        unique = sorted(set(missing))
        raise FileNotFoundError(f"missing BIRD database(s): {unique[:5]} (total {len(unique)})")
    if not cases:
        raise ValueError(f"no usable BIRD cases under {root}")
    return _stratified_subset(cases, limit) if limit is not None else cases


__all__ = [
    "EvalCase",
    "derive_policy",
    "load_bird_cases",
    "load_ecommerce_cases",
]