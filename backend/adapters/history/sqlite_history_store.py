"""SQLite-backed query history store (C30).

Boundary notes:

- Lives under ``backend/adapters/`` because it needs the ``sqlite3`` driver; the
  architecture guard forbids concrete drivers in ``backend/api/`` and
  ``backend/observability/``.
- Never touches the filesystem in ``__init__``: ``backend/api/main.py`` runs
  ``create_app()`` at import time, which also happens during pytest collection. The
  database file (and its parent directory) is created on the first write only.
- One connection per operation. FastAPI executes sync routes in a thread pool, so a
  shared long-lived connection would need ``check_same_thread=False`` plus locking;
  short-lived connections with WAL + ``busy_timeout`` are simpler and equally safe at
  this scale (single process, a handful of records per query).
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional, Union
from uuid import uuid4

from backend.contracts.history import BaseHistoryStore, HistoryDetail, HistoryListItem
from backend.contracts.models import PipelineStatus, QueryRequest, QueryResponse

_SCHEMA_VERSION = 1

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS query_history (
    id            TEXT PRIMARY KEY,
    trace_id      TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    question      TEXT NOT NULL,
    status        TEXT NOT NULL,
    duration_ms   REAL NOT NULL,
    repair_count  INTEGER NOT NULL DEFAULT 0,
    row_count     INTEGER,
    error_code    TEXT,
    request_json  TEXT NOT NULL,
    response_json TEXT NOT NULL
)
"""

_CREATE_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_history_created "
    "ON query_history(created_at DESC, id DESC)"
)

_SUMMARY_COLUMNS = (
    "id, trace_id, created_at, question, status, duration_ms, "
    "repair_count, row_count, error_code"
)

_INSERT_SQL = (
    "INSERT INTO query_history ("
    "id, trace_id, created_at, question, status, duration_ms, "
    "repair_count, row_count, error_code, request_json, response_json"
    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)

_ORDER_CLAUSE = "ORDER BY created_at DESC, id DESC"


class SqliteHistoryStore(BaseHistoryStore):
    """Persist finished queries so the UI can re-view them after a refresh."""

    def __init__(self, db_path: Union[str, Path], max_records: int = 200) -> None:
        self._db_path = Path(db_path)
        self._max_records = max(1, int(max_records))

    # --- BaseHistoryStore -------------------------------------------------
    def append(self, request: QueryRequest, response: QueryResponse) -> HistoryListItem:
        item = self._build_item(uuid4().hex, request, response)
        with self._session(write=True) as conn:
            if conn is None:  # pragma: no cover - write sessions always open a connection
                raise RuntimeError("history database is unavailable")
            conn.execute(
                _INSERT_SQL,
                (
                    item.id,
                    item.trace_id,
                    item.created_at.isoformat(),
                    item.question,
                    item.status.value,
                    item.duration_ms,
                    item.repair_count,
                    item.row_count,
                    item.error_code,
                    request.model_dump_json(),
                    response.model_dump_json(),
                ),
            )
            conn.commit()
        self.prune(self._max_records)
        return item

    def list(self, *, limit: int = 20, offset: int = 0) -> list[HistoryListItem]:
        safe_limit = max(1, int(limit))
        safe_offset = max(0, int(offset))
        rows = self._fetch_all(
            f"SELECT {_SUMMARY_COLUMNS} FROM query_history {_ORDER_CLAUSE} LIMIT ? OFFSET ?",
            (safe_limit, safe_offset),
        )
        return [self._row_to_item(row) for row in rows]

    def get(self, record_id: str) -> Optional[HistoryDetail]:
        with self._session(write=False) as conn:
            if conn is None:
                return None
            try:
                row = conn.execute(
                    "SELECT request_json, response_json, "
                    f"{_SUMMARY_COLUMNS} FROM query_history WHERE id = ?",
                    (record_id,),
                ).fetchone()
            except sqlite3.OperationalError:
                # Empty/foreign file: table not created yet behaves like "no records".
                return None
        if row is None:
            return None
        return HistoryDetail(
            item=self._row_to_item(row),
            request=QueryRequest.model_validate_json(row["request_json"]),
            response=QueryResponse.model_validate_json(row["response_json"]),
        )

    def clear(self) -> int:
        with self._session(write=False) as conn:
            if conn is None:
                return 0
            try:
                cursor = conn.execute("DELETE FROM query_history")
                conn.commit()
            except sqlite3.OperationalError:
                return 0
            return cursor.rowcount

    def prune(self, keep: int) -> int:
        safe_keep = max(0, int(keep))
        with self._session(write=False) as conn:
            if conn is None:
                return 0
            try:
                cursor = conn.execute(
                    "DELETE FROM query_history WHERE id NOT IN ("
                    f"SELECT id FROM query_history {_ORDER_CLAUSE} LIMIT ?)",
                    (safe_keep,),
                )
                conn.commit()
            except sqlite3.OperationalError:
                return 0
            return cursor.rowcount

    # --- internals --------------------------------------------------------
    @contextmanager
    def _session(self, *, write: bool) -> Iterator[Optional[sqlite3.Connection]]:
        """Yield a connection, or ``None`` for reads when the database does not exist."""
        if write:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        elif not self._db_path.exists():
            yield None
            return

        conn = sqlite3.connect(self._db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            if write:
                self._ensure_schema(conn)
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute(_CREATE_TABLE)
        conn.execute(_CREATE_INDEX)
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        conn.commit()

    def _fetch_all(
        self, sql: str, params: tuple[object, ...]
    ) -> list[sqlite3.Row]:
        with self._session(write=False) as conn:
            if conn is None:
                return []
            try:
                return conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                return []

    @staticmethod
    def _build_item(
        record_id: str, request: QueryRequest, response: QueryResponse
    ) -> HistoryListItem:
        data = response.data
        return HistoryListItem(
            id=record_id,
            trace_id=response.trace_id,
            created_at=datetime.now(timezone.utc),
            question=request.question,
            status=response.status,
            duration_ms=float(response.total_duration_ms),
            repair_count=int(response.repair_count),
            row_count=data.row_count if data is not None else None,
            error_code=response.error.code.value if response.error is not None else None,
        )

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> HistoryListItem:
        return HistoryListItem(
            id=row["id"],
            trace_id=row["trace_id"],
            created_at=datetime.fromisoformat(row["created_at"]),
            question=row["question"],
            status=PipelineStatus(row["status"]),
            duration_ms=float(row["duration_ms"]),
            repair_count=int(row["repair_count"]),
            row_count=None if row["row_count"] is None else int(row["row_count"]),
            error_code=row["error_code"],
        )
