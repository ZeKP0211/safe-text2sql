"""In-memory / fixture-backed SQLite database stub implementing BaseDatabaseAdapter."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from backend.contracts import (
    BaseDatabaseAdapter,
    ColumnSchema,
    ExecutionResult,
    ForeignKeySchema,
    SchemaMetadata,
    TableSchema,
)
from data.init_dev_fixture import seed_connection


class StubDatabaseAdapter(BaseDatabaseAdapter):
    """Lightweight BaseDatabaseAdapter backed by in-memory SQLite or dev_fixture.db."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        self._db_path = Path(db_path) if db_path is not None else None
        self._memory_conn: Optional[sqlite3.Connection] = None
        if self._db_path is None:
            self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
            seed_connection(self._memory_conn)
            self._memory_conn.execute("PRAGMA query_only = ON;")

    @property
    def dialect(self) -> str:
        return "sqlite"

    def _get_connection(self) -> tuple[sqlite3.Connection, bool]:
        if self._memory_conn is not None:
            return self._memory_conn, False
        assert self._db_path is not None
        uri = f"file:{self._db_path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn, True

    def get_schema(
        self,
        allowed_tables: Optional[list[str]] = None,
        allowed_columns: Optional[dict[str, list[str]]] = None,
    ) -> SchemaMetadata:
        conn, should_close = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name;"
            )
            all_tables = [row[0] for row in cursor.fetchall()]
            if allowed_tables is not None:
                allowed_set = {t.lower() for t in allowed_tables}
                selected_tables = [t for t in all_tables if t.lower() in allowed_set]
            else:
                selected_tables = all_tables

            allowed_cols_by_table = (
                {tbl.lower(): {c.lower() for c in cols} for tbl, cols in allowed_columns.items()}
                if allowed_columns
                else {}
            )

            tables: list[TableSchema] = []
            resolved_columns: dict[str, list[str]] = {}
            for table_name in selected_tables:
                col_allow = allowed_cols_by_table.get(table_name.lower())
                cursor.execute(f"PRAGMA table_info('{table_name}');")
                cols: list[ColumnSchema] = []
                for row in cursor.fetchall():
                    col_name = row[1]
                    if col_allow is not None and col_name.lower() not in col_allow:
                        continue
                    cols.append(
                        ColumnSchema(
                            name=col_name,
                            data_type=row[2] or "TEXT",
                            nullable=not bool(row[3]),
                            is_primary_key=bool(row[5]),
                        )
                    )
                cursor.execute(f"PRAGMA foreign_key_list('{table_name}');")
                fks: list[ForeignKeySchema] = []
                for row in cursor.fetchall():
                    ref_table = row[2]
                    from_col = row[3]
                    to_col = row[4]
                    if allowed_tables is None or ref_table.lower() in {
                        t.lower() for t in selected_tables
                    }:
                        fks.append(
                            ForeignKeySchema(
                                column=from_col,
                                ref_table=ref_table,
                                ref_column=to_col,
                            )
                        )
                tables.append(
                    TableSchema(
                        name=table_name,
                        columns=cols,
                        foreign_keys=fks,
                    )
                )
                resolved_columns[table_name] = [c.name for c in cols]

            return SchemaMetadata(
                dialect=self.dialect,
                tables=tables,
                allowed_tables=selected_tables,
                allowed_columns=resolved_columns,
            )
        finally:
            if should_close:
                conn.close()

    def explain(self, sql: str) -> list[str]:
        conn, should_close = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(f"EXPLAIN QUERY PLAN {sql}")
            return [str(row[3]) for row in cursor.fetchall()]
        finally:
            if should_close:
                conn.close()

    @staticmethod
    def _infer_column_types(
        columns: list[str], rows: list[dict[str, object]]
    ) -> dict[str, str]:
        inferred: dict[str, str] = {}
        for col in columns:
            col_type = "UNKNOWN"
            for row in rows:
                val = row.get(col)
                if val is None:
                    continue
                if isinstance(val, bool):
                    col_type = "BOOLEAN"
                elif isinstance(val, int):
                    col_type = "INTEGER"
                elif isinstance(val, float):
                    col_type = "REAL"
                else:
                    col_type = "TEXT"
                break
            inferred[col] = col_type
        return inferred

    def execute_readonly(
        self,
        sql: str,
        *,
        max_rows: int = 100,
        timeout_seconds: float = 5.0,
    ) -> ExecutionResult:
        conn, should_close = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(f"EXPLAIN QUERY PLAN {sql}")
            explain_plan = [str(row[3]) for row in cursor.fetchall()]

            cursor.execute(sql)
            fetched = cursor.fetchmany(max_rows + 1)
            truncated = len(fetched) > max_rows
            sliced = fetched[:max_rows]
            columns = [desc[0] for desc in (cursor.description or [])]
            rows = [dict(zip(columns, tuple(r))) for r in sliced]
            return ExecutionResult(
                columns=columns,
                column_types=self._infer_column_types(columns, rows),
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
                explain_plan=explain_plan,
                risk_warnings=[],
            )
        finally:
            if should_close:
                conn.close()

    def close(self) -> None:
        if self._memory_conn is not None:
            self._memory_conn.close()
            self._memory_conn = None
