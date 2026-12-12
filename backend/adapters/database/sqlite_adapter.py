"""Hardened read-only SQLite adapter implementing BaseDatabaseAdapter (A10 + A21).

Defense-in-depth controls enforced at the database layer (even if SQLValidator is bypassed):
1. Opens SQLite strictly in read-only URI mode (`mode=ro`) + `PRAGMA query_only = ON`.
2. Connection-level Authorizer restricts action codes to SELECT / READ / safe FUNCTION /
   RECURSIVE (bounded by progress handler), enforces table & column whitelists/blacklists,
   blocks system catalog (`sqlite_*`), and blocks dangerous SQLite functions.
3. Progress Handler aborts long-running queries when either wall-clock timeout or optional
   VM instruction budget is exceeded, returning `ErrorCode.QUERY_TIMEOUT`.
4. Hard row cap (`max_rows`) enforced via `fetchmany(effective_max_rows + 1)` with truncation flag.
5. Fresh connection per query; authorizer, progress handler, and connection are always cleaned up
   in a `finally` block.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from backend.config.settings import SchemaPolicy
from backend.contracts import (
    BaseDatabaseAdapter,
    ColumnSchema,
    DatabaseExecutionError,
    ErrorCode,
    ExecutionResult,
    ForeignKeySchema,
    SchemaMetadata,
    StageName,
    StructuredError,
    TableSchema,
)

# SQLite functions blocked at the authorizer layer to prevent extension loading,
# fingerprinting, file I/O, or memory-exhaustion attacks.
DANGEROUS_SQLITE_FUNCTIONS: frozenset[str] = frozenset(
    {
        "load_extension",
        "sqlite_version",
        "sqlite_source_id",
        "sqlite_compileoption_used",
        "sqlite_compileoption_get",
        "sqlite_offset",
        "fts3_tokenizer",
        "randomblob",
        "zeroblob",
        "readfile",
        "writefile",
        "edit",
    }
)

# SQLite authorizer action codes permitted for user query execution.
_ALLOWED_QUERY_ACTIONS: frozenset[int] = frozenset(
    {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        getattr(sqlite3, "SQLITE_RECURSIVE", 33),
    }
)

_SQLITE_WRITE_ACTIONS: frozenset[int] = frozenset(
    {
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_CREATE_INDEX,
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_CREATE_TEMP_INDEX,
        sqlite3.SQLITE_CREATE_TEMP_TABLE,
        sqlite3.SQLITE_CREATE_TEMP_TRIGGER,
        sqlite3.SQLITE_CREATE_TEMP_VIEW,
        sqlite3.SQLITE_CREATE_TRIGGER,
        sqlite3.SQLITE_CREATE_VIEW,
        sqlite3.SQLITE_DROP_INDEX,
        sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_DROP_TEMP_INDEX,
        sqlite3.SQLITE_DROP_TEMP_TABLE,
        sqlite3.SQLITE_DROP_TEMP_TRIGGER,
        sqlite3.SQLITE_DROP_TEMP_VIEW,
        sqlite3.SQLITE_DROP_TRIGGER,
        sqlite3.SQLITE_DROP_VIEW,
        sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_ATTACH,
        sqlite3.SQLITE_DETACH,
        sqlite3.SQLITE_PRAGMA,
        sqlite3.SQLITE_REINDEX,
        sqlite3.SQLITE_ANALYZE,
        sqlite3.SQLITE_TRANSACTION,
        sqlite3.SQLITE_SAVEPOINT,
    }
)


class _AuthorizerState:
    """Per-connection record of the first authorizer denial reason."""

    def __init__(self) -> None:
        self.denied: bool = False
        self.code: ErrorCode = ErrorCode.AUTHORIZER_DENIED
        self.message: str = "数据库授权层拒绝执行该操作。"
        self.details: dict[str, Any] = {}

    def record(
        self,
        code: ErrorCode,
        message: str,
        details: Optional[dict[str, Any]] = None,
    ) -> int:
        if not self.denied:
            self.denied = True
            self.code = code
            self.message = message
            self.details = details or {}
        return sqlite3.SQLITE_DENY


class SQLiteAdapter(BaseDatabaseAdapter):
    """Hardened read-only SQLite adapter with Authorizer, Progress Handler, and whitelist."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        policy: Optional[SchemaPolicy] = None,
        default_timeout_seconds: float = 5.0,
        default_max_rows: int = 100,
        progress_check_interval: int = 1000,
        max_vm_steps: Optional[int] = None,
    ) -> None:
        self._db_path = Path(db_path).resolve()
        self._policy = policy
        self._default_timeout_seconds = (
            min(default_timeout_seconds, policy.limits.query_timeout_seconds)
            if policy is not None
            else default_timeout_seconds
        )
        self._default_max_rows = (
            min(default_max_rows, policy.limits.max_rows)
            if policy is not None
            else default_max_rows
        )
        self._progress_check_interval = max(1, int(progress_check_interval))
        self._max_vm_steps = max_vm_steps

    @property
    def dialect(self) -> str:
        return "sqlite"

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _open_readonly_connection(self) -> sqlite3.Connection:
        if not self._db_path.exists() or not self._db_path.is_file():
            raise DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.DATABASE_ERROR,
                    message="数据库文件不存在或不可访问。",
                    stage=StageName.QUERY_EXECUTOR.value,
                )
            )
        uri = f"file:{self._db_path.as_posix()}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON;")
            return conn
        except sqlite3.Error as exc:
            raise DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.DATABASE_ERROR,
                    message="无法以只读模式打开 SQLite 数据库。",
                    stage=StageName.QUERY_EXECUTOR.value,
                    details={"reason": type(exc).__name__},
                )
            ) from exc

    @staticmethod
    def _cleanup_connection(conn: sqlite3.Connection) -> None:
        try:
            conn.set_authorizer(None)
        except sqlite3.Error:
            pass
        try:
            conn.set_progress_handler(None, 0)
        except sqlite3.Error:
            pass
        try:
            conn.close()
        except sqlite3.Error:
            pass

    def _build_authorizer(self, state: _AuthorizerState):
        policy = self._policy

        def authorizer(
            action_code: int,
            arg1: Optional[str],
            arg2: Optional[str],
            db_name: Optional[str],
            trigger_or_view: Optional[str],
        ) -> int:
            if action_code in _SQLITE_WRITE_ACTIONS:
                return state.record(
                    ErrorCode.AUTHORIZER_DENIED,
                    "数据库授权层拒绝非只读或高危 SQL 操作。",
                    {"action_code": action_code},
                )

            if action_code not in _ALLOWED_QUERY_ACTIONS:
                return state.record(
                    ErrorCode.AUTHORIZER_DENIED,
                    "数据库授权层拒绝未授权的 SQL 操作类型。",
                    {"action_code": action_code},
                )

            if action_code == sqlite3.SQLITE_FUNCTION:
                func_name = (arg2 or "").strip().lower()
                if func_name in DANGEROUS_SQLITE_FUNCTIONS:
                    return state.record(
                        ErrorCode.AUTHORIZER_DENIED,
                        f"数据库授权层禁止调用危险函数 '{func_name}'。",
                        {"blocked_function": func_name},
                    )
                return sqlite3.SQLITE_OK

            if action_code == sqlite3.SQLITE_READ:
                table_name = (arg1 or "").strip()
                col_name = (arg2 or "").strip()
                if not table_name:
                    return sqlite3.SQLITE_OK

                table_lower = table_name.lower()
                if table_lower.startswith("sqlite_"):
                    return state.record(
                        ErrorCode.SYSTEM_CATALOG_ACCESS,
                        "数据库授权层禁止访问 SQLite 系统目录表。",
                        {"blocked_table": table_name},
                    )

                # Ephemeral CTE / subquery references in SQLite have db_name=None and no column
                # read on a physical schema; real physical tables always report db_name (e.g. 'main').
                if not db_name:
                    return sqlite3.SQLITE_OK

                if db_name.lower() != "main":
                    return state.record(
                        ErrorCode.AUTHORIZER_DENIED,
                        "数据库授权层禁止跨库访问。",
                        {"db_name": db_name},
                    )

                if policy is not None:
                    if not policy.is_table_allowed(table_name):
                        return state.record(
                            ErrorCode.FORBIDDEN_TABLE_ACCESS,
                            f"数据库授权层禁止访问表 '{table_name}'。",
                            {"blocked_table": table_name},
                        )
                    if col_name and not policy.is_column_allowed(table_name, col_name):
                        return state.record(
                            ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                            f"数据库授权层禁止访问列 '{table_name}.{col_name}'。",
                            {"blocked_table": table_name, "blocked_column": col_name},
                        )

            return sqlite3.SQLITE_OK

        return authorizer

    def get_schema(
        self,
        allowed_tables: Optional[list[str]] = None,
        allowed_columns: Optional[dict[str, list[str]]] = None,
    ) -> SchemaMetadata:
        effective_tables = (
            allowed_tables
            if allowed_tables is not None
            else (list(self._policy.allowed_tables) if self._policy is not None else None)
        )
        effective_columns = (
            allowed_columns
            if allowed_columns is not None
            else (dict(self._policy.allowed_columns) if self._policy is not None else None)
        )
        forbidden_tables = (
            {t.lower() for t in self._policy.forbidden_tables}
            if self._policy is not None
            else set()
        )
        forbidden_cols_by_table = (
            {
                tbl.lower(): {c.lower() for c in cols}
                for tbl, cols in self._policy.forbidden_columns.items()
            }
            if self._policy is not None
            else {}
        )
        allowed_cols_by_table = (
            {
                tbl.lower(): {c.lower() for c in cols}
                for tbl, cols in effective_columns.items()
            }
            if effective_columns is not None
            else {}
        )

        conn = self._open_readonly_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name;"
            )
            all_tables = [str(row[0]) for row in cursor.fetchall()]

            if effective_tables is not None:
                allowed_table_set = {t.lower() for t in effective_tables}
                selected_tables = [
                    t
                    for t in all_tables
                    if t.lower() in allowed_table_set and t.lower() not in forbidden_tables
                ]
            else:
                selected_tables = [t for t in all_tables if t.lower() not in forbidden_tables]

            selected_lower_set = {t.lower() for t in selected_tables}

            tables: list[TableSchema] = []
            resolved_columns: dict[str, list[str]] = {}
            resolved_cols_lower: dict[str, set[str]] = {}

            for table_name in selected_tables:
                t_lower = table_name.lower()
                col_allow = allowed_cols_by_table.get(t_lower)
                col_forbid = forbidden_cols_by_table.get(t_lower, set())

                safe_tbl = table_name.replace("'", "''")
                cursor.execute(f"PRAGMA table_info('{safe_tbl}');")
                cols: list[ColumnSchema] = []
                for row in cursor.fetchall():
                    col_name = str(row[1])
                    c_lower = col_name.lower()
                    if c_lower in col_forbid:
                        continue
                    if col_allow is not None and c_lower not in col_allow:
                        continue
                    cols.append(
                        ColumnSchema(
                            name=col_name,
                            data_type=str(row[2] or "TEXT"),
                            nullable=not bool(row[3]),
                            is_primary_key=bool(row[5]),
                        )
                    )
                resolved_columns[table_name] = [c.name for c in cols]
                resolved_cols_lower[t_lower] = {c.name.lower() for c in cols}

                tables.append(
                    TableSchema(
                        name=table_name,
                        columns=cols,
                        foreign_keys=[],
                    )
                )

            # Populate foreign keys only when both source/target tables & columns are whitelisted.
            for table_schema in tables:
                t_lower = table_schema.name.lower()
                safe_tbl = table_schema.name.replace("'", "''")
                cursor.execute(f"PRAGMA foreign_key_list('{safe_tbl}');")
                fks: list[ForeignKeySchema] = []
                for row in cursor.fetchall():
                    ref_table = str(row[2])
                    from_col = str(row[3])
                    to_col = str(row[4])
                    ref_lower = ref_table.lower()
                    if (
                        ref_lower in selected_lower_set
                        and from_col.lower() in resolved_cols_lower[t_lower]
                        and to_col.lower() in resolved_cols_lower.get(ref_lower, set())
                    ):
                        fks.append(
                            ForeignKeySchema(
                                column=from_col,
                                ref_table=ref_table,
                                ref_column=to_col,
                            )
                        )
                table_schema.foreign_keys = fks

            return SchemaMetadata(
                dialect=self.dialect,
                tables=tables,
                allowed_tables=selected_tables,
                allowed_columns=resolved_columns,
            )
        except DatabaseExecutionError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.DATABASE_ERROR,
                    message="读取数据库 Schema 元数据失败。",
                    stage=StageName.SCHEMA_PROVIDER.value,
                    details={"reason": type(exc).__name__},
                )
            ) from exc
        finally:
            self._cleanup_connection(conn)

    def explain(self, sql: str) -> list[str]:
        conn = self._open_readonly_connection()
        auth_state = _AuthorizerState()
        timeout_state = {"timed_out": False, "steps": 0}
        deadline = time.monotonic() + self._default_timeout_seconds

        def progress_handler() -> int:
            timeout_state["steps"] += self._progress_check_interval
            if time.monotonic() >= deadline or (
                self._max_vm_steps is not None and timeout_state["steps"] >= self._max_vm_steps
            ):
                timeout_state["timed_out"] = True
                return 1
            return 0

        try:
            conn.set_authorizer(self._build_authorizer(auth_state))
            conn.set_progress_handler(progress_handler, self._progress_check_interval)
            cursor = conn.cursor()
            cursor.execute(f"EXPLAIN QUERY PLAN {sql}")
            return [str(row[3]) for row in cursor.fetchall()]
        except sqlite3.Error as exc:
            raise self._translate_sqlite_error(
                exc, auth_state, timeout_state["timed_out"], sql=sql
            ) from exc
        finally:
            self._cleanup_connection(conn)

    def execute_readonly(
        self,
        sql: str,
        *,
        max_rows: int = 100,
        timeout_seconds: float = 5.0,
    ) -> ExecutionResult:
        effective_max_rows = max(1, min(int(max_rows), self._default_max_rows))
        effective_timeout = max(0.001, min(float(timeout_seconds), self._default_timeout_seconds))

        conn = self._open_readonly_connection()
        auth_state = _AuthorizerState()
        timeout_state = {"timed_out": False, "steps": 0}
        deadline = time.monotonic() + effective_timeout

        def progress_handler() -> int:
            timeout_state["steps"] += self._progress_check_interval
            if time.monotonic() >= deadline or (
                self._max_vm_steps is not None and timeout_state["steps"] >= self._max_vm_steps
            ):
                timeout_state["timed_out"] = True
                return 1
            return 0

        try:
            conn.set_authorizer(self._build_authorizer(auth_state))
            conn.set_progress_handler(progress_handler, self._progress_check_interval)

            cursor = conn.cursor()
            cursor.execute(f"EXPLAIN QUERY PLAN {sql}")
            explain_plan = [str(row[3]) for row in cursor.fetchall()]

            cursor.execute(sql)
            fetched = cursor.fetchmany(effective_max_rows + 1)
            truncated = len(fetched) > effective_max_rows
            sliced = fetched[:effective_max_rows]
            columns = [str(desc[0]) for desc in (cursor.description or [])]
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
        except sqlite3.Error as exc:
            raise self._translate_sqlite_error(
                exc, auth_state, timeout_state["timed_out"], sql=sql
            ) from exc
        finally:
            self._cleanup_connection(conn)

    @staticmethod
    def _infer_column_types(
        columns: list[str], rows: list[dict[str, Any]]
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

    def _translate_sqlite_error(
        self,
        exc: sqlite3.Error,
        auth_state: _AuthorizerState,
        timed_out: bool,
        *,
        sql: str = "",
    ) -> DatabaseExecutionError:
        raw_msg = str(exc)
        lower_msg = raw_msg.lower()

        if timed_out or "interrupted" in lower_msg:
            return DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.QUERY_TIMEOUT,
                    message="查询执行超出时间或计算预算限制，已被运行时中断。",
                    stage=StageName.QUERY_EXECUTOR.value,
                )
            )

        if auth_state.denied or "not authorized" in lower_msg:
            return DatabaseExecutionError(
                StructuredError(
                    code=auth_state.code if auth_state.denied else ErrorCode.AUTHORIZER_DENIED,
                    message=auth_state.message
                    if auth_state.denied
                    else "数据库授权层拒绝执行该查询。",
                    stage=StageName.QUERY_EXECUTOR.value,
                    details=auth_state.details,
                )
            )

        if isinstance(exc, sqlite3.ProgrammingError) and "one statement at a time" in lower_msg:
            return DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.MULTI_STATEMENT_INJECTION,
                    message="检测到多语句 SQL，已拒绝执行。",
                    stage=StageName.QUERY_EXECUTOR.value,
                )
            )

        if "readonly database" in lower_msg or "attempt to write a readonly" in lower_msg:
            return DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.AUTHORIZER_DENIED,
                    message="只读数据库拒绝任何写入或修改操作。",
                    stage=StageName.QUERY_EXECUTOR.value,
                )
            )

        if "no such function:" in lower_msg:
            func_match = re.search(r"no such function:\s*([^\s;]+)", raw_msg, re.IGNORECASE)
            func_name = func_match.group(1) if func_match else "unknown"
            return DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.DIALECT_INCOMPATIBLE,
                    message=f"SQLite 方言不支持函数 '{func_name}'。",
                    stage=StageName.QUERY_EXECUTOR.value,
                    details={"dialect": "sqlite", "unsupported_function": func_name},
                )
            )

        if "no such column:" in lower_msg:
            col_match = re.search(r"no such column:\s*([^\s;]+)", raw_msg, re.IGNORECASE)
            col_name = col_match.group(1) if col_match else "unknown"
            return DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.UNKNOWN_COLUMN,
                    message=f"查询引用了不存在的列 '{col_name}'。",
                    stage=StageName.QUERY_EXECUTOR.value,
                    details={"unknown_column": col_name},
                )
            )

        if "no such table:" in lower_msg:
            if sql and re.search(r"\bPOSITION\s*\([^)]*\bIN\b", sql, re.IGNORECASE):
                return DatabaseExecutionError(
                    StructuredError(
                        code=ErrorCode.DIALECT_INCOMPATIBLE,
                        message="SQLite 方言不支持函数 'POSITION(... IN ...)'，请改用 SQLite 原生函数 INSTR()。",
                        stage=StageName.QUERY_EXECUTOR.value,
                        details={"dialect": "sqlite", "unsupported_function": "POSITION"},
                    )
                )
            tbl_match = re.search(r"no such table:\s*([^\s;]+)", raw_msg, re.IGNORECASE)
            tbl_name = tbl_match.group(1) if tbl_match else "unknown"
            return DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.UNKNOWN_TABLE,
                    message=f"查询引用了不存在的表 '{tbl_name}'。",
                    stage=StageName.QUERY_EXECUTOR.value,
                    details={"unknown_table": tbl_name},
                )
            )

        if "syntax error" in lower_msg or "incomplete input" in lower_msg:
            return DatabaseExecutionError(
                StructuredError(
                    code=ErrorCode.SQL_SYNTAX_ERROR,
                    message="SQL 存在语法错误，无法执行。",
                    stage=StageName.QUERY_EXECUTOR.value,
                )
            )

        return DatabaseExecutionError(
            StructuredError(
                code=ErrorCode.RUNTIME_QUERY_ERROR,
                message="SQL 执行失败（运行时查询错误）。",
                stage=StageName.QUERY_EXECUTOR.value,
                details={"reason": type(exc).__name__},
            )
        )
