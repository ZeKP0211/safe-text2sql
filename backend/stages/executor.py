"""Query execution and heuristic plan risk-control stage (A12 + A22).

Depends ONLY on `backend.contracts` (strict Dependency Inversion Principle — never imports
concrete database drivers or adapters).

Responsibilities:
1. Executes ONLY `context.validated_sql` (refuses unvalidated candidate SQL).
2. Calls `BaseDatabaseAdapter.explain()` to inspect the execution plan and attach heuristic
   `RiskWarning` entries (e.g., full table scan, potential Cartesian / unjoined multi-table scan).
   Heuristic warnings do NOT claim to catch all query costs; hard runtime limits remain primary.
3. Enforces effective `max_rows` and `timeout_seconds` bounds when invoking `execute_readonly()`.
4. Preserves empty results, `NULL` values, column names/types, and truncation warnings cleanly.
5. Classifies runtime errors cleanly into `StageStatus.BLOCKED` (security / timeout) vs
   `StageStatus.FAILED` (repairable runtime / dialect errors or database errors).
"""

from __future__ import annotations

import re
from typing import Optional

from backend.contracts import (
    BaseDatabaseAdapter,
    BaseStage,
    DatabaseExecutionError,
    ErrorCode,
    ExecutionResult,
    QueryContext,
    RiskWarning,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
)

_FULL_SCAN_RE = re.compile(r"\bSCAN\s+(?:TABLE\s+)?([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_INDEX_USAGE_RE = re.compile(r"\bUSING\s+(?:COVERING\s+)?INDEX\b", re.IGNORECASE)
_SUBQUERY_SCAN_RE = re.compile(r"\bSCAN\s+(?:SUBQUERY|CONSTANT\s+ROW)\b", re.IGNORECASE)
_CROSS_JOIN_RE = re.compile(r"\bCROSS\s+JOIN\b", re.IGNORECASE)
_COMMA_JOIN_RE = re.compile(r"\bFROM\s+[^;]*,", re.IGNORECASE)
_HAS_JOIN_RE = re.compile(r"\bJOIN\b", re.IGNORECASE)
_HAS_JOIN_COND_RE = re.compile(r"\b(?:ON|USING)\b", re.IGNORECASE)


class QueryExecutor(BaseStage):
    """Read-only SQL execution stage with heuristic plan warnings and runtime error classification."""

    def __init__(
        self,
        db_adapter: BaseDatabaseAdapter,
        *,
        default_max_rows: int = 100,
        default_timeout_seconds: float = 5.0,
    ) -> None:
        self._db_adapter = db_adapter
        self._default_max_rows = max(1, int(default_max_rows))
        self._default_timeout_seconds = max(0.01, float(default_timeout_seconds))

    @property
    def name(self) -> StageName:
        return StageName.QUERY_EXECUTOR

    def run(self, context: QueryContext) -> StageResult:
        sql = (context.validated_sql or "").strip()
        if not sql:
            error = StructuredError(
                code=ErrorCode.VALIDATION_ERROR,
                message="缺少已通过安全校验的 SQL，拒绝执行。",
                stage=self.name.value,
            )
            context.last_error = error
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary="Failed: validated_sql is missing",
                error=error,
            )

        effective_max_rows = min(context.request.max_rows, self._default_max_rows)
        effective_timeout = self._default_timeout_seconds

        try:
            explain_plan = self._db_adapter.explain(sql)
            plan_warnings = self._analyze_explain_plan(sql, explain_plan)

            result = self._db_adapter.execute_readonly(
                sql,
                max_rows=effective_max_rows,
                timeout_seconds=effective_timeout,
            )
        except DatabaseExecutionError as exc:
            return self._handle_structured_error(context, exc.error)
        except Exception as exc:  # Fallback for test stubs raising raw exceptions
            return self._handle_untyped_exception(context, exc)

        normalized_result = self._finalize_result(
            result,
            explain_plan=explain_plan,
            plan_warnings=plan_warnings,
            effective_max_rows=effective_max_rows,
        )
        context.execution_result = normalized_result
        context.last_error = None
        if normalized_result.risk_warnings:
            context.risk_warnings = self._merge_warnings(
                context.risk_warnings, normalized_result.risk_warnings
            )

        warning_note = (
            f" with {len(normalized_result.risk_warnings)} risk warning(s)"
            if normalized_result.risk_warnings
            else ""
        )
        return StageResult(
            stage=self.name,
            status=StageStatus.SUCCESS,
            output_summary=(
                f"Returned {normalized_result.row_count} rows "
                f"(truncated={normalized_result.truncated}){warning_note}"
            ),
            metadata={
                "row_count": normalized_result.row_count,
                "truncated": normalized_result.truncated,
                "risk_warning_codes": [w.code for w in normalized_result.risk_warnings],
            },
        )

    @staticmethod
    def _analyze_explain_plan(sql: str, explain_plan: list[str]) -> list[RiskWarning]:
        """Heuristically inspect EXPLAIN QUERY PLAN lines for full scans and Cartesian joins.

        Note: This heuristic cannot identify every expensive query plan; runtime timeout and row
        limits enforced by the database adapter remain the authoritative safety controls.
        """
        warnings: list[RiskWarning] = []
        full_scan_tables: list[str] = []

        for line in explain_plan:
            if _SUBQUERY_SCAN_RE.search(line) or _INDEX_USAGE_RE.search(line):
                continue
            match = _FULL_SCAN_RE.search(line)
            if match:
                table_name = match.group(1)
                full_scan_tables.append(table_name)
                warnings.append(
                    RiskWarning(
                        code="FULL_TABLE_SCAN",
                        severity="low",
                        message=f"EXPLAIN 检测到表 '{table_name}' 存在全表扫描。",
                        detail=line,
                    )
                )

        has_cartesian_syntax = bool(_CROSS_JOIN_RE.search(sql)) or bool(
            _COMMA_JOIN_RE.search(sql) and not _HAS_JOIN_COND_RE.search(sql)
        )
        has_unconditioned_join = bool(
            _HAS_JOIN_RE.search(sql) and not _HAS_JOIN_COND_RE.search(sql)
        )
        if has_cartesian_syntax or has_unconditioned_join or len(full_scan_tables) >= 2:
            warnings.append(
                RiskWarning(
                    code="CARTESIAN_JOIN_RISK",
                    severity="high" if (has_cartesian_syntax or has_unconditioned_join) else "medium",
                    message="EXPLAIN 检测到可能存在无连接条件或多表连续全表扫描（笛卡尔积风险），运行时受超时与行数硬限制保护。",
                    detail="; ".join(explain_plan[:3]) if explain_plan else None,
                )
            )

        return warnings

    @classmethod
    def _finalize_result(
        cls,
        result: ExecutionResult,
        *,
        explain_plan: list[str],
        plan_warnings: list[RiskWarning],
        effective_max_rows: int,
    ) -> ExecutionResult:
        extra_warnings: list[RiskWarning] = list(plan_warnings)
        if result.truncated:
            extra_warnings.append(
                RiskWarning(
                    code="RESULT_TRUNCATED",
                    severity="low",
                    message=f"返回结果超过行数上限（{effective_max_rows} 行），已截断显示。",
                )
            )

        merged_warnings = cls._merge_warnings(result.risk_warnings, extra_warnings)
        return result.model_copy(
            update={
                "row_count": len(result.rows),
                "explain_plan": result.explain_plan or explain_plan,
                "risk_warnings": merged_warnings,
            }
        )

    @staticmethod
    def _merge_warnings(
        existing: list[RiskWarning], incoming: list[RiskWarning]
    ) -> list[RiskWarning]:
        seen: set[tuple[str, Optional[str]]] = set()
        merged: list[RiskWarning] = []
        for warning in [*existing, *incoming]:
            key = (warning.code, warning.detail)
            if key not in seen:
                seen.add(key)
                merged.append(warning)
        return merged

    def _handle_structured_error(
        self, context: QueryContext, error: StructuredError
    ) -> StageResult:
        normalized = error.model_copy(update={"stage": self.name.value})
        context.execution_result = None
        context.last_error = normalized
        status = (
            StageStatus.BLOCKED
            if (
                normalized.code.is_security_violation
                or normalized.code == ErrorCode.QUERY_TIMEOUT
            )
            else StageStatus.FAILED
        )
        return StageResult(
            stage=self.name,
            status=status,
            output_summary=f"{status.value.capitalize()}: {normalized.code.value}",
            error=normalized,
        )

    def _handle_untyped_exception(
        self, context: QueryContext, exc: Exception
    ) -> StageResult:
        lower_msg = str(exc).lower()
        if "timeout" in lower_msg or "interrupted" in lower_msg:
            code = ErrorCode.QUERY_TIMEOUT
            msg = "查询执行超时，已被中断。"
        elif "not authorized" in lower_msg or "readonly" in lower_msg:
            code = ErrorCode.AUTHORIZER_DENIED
            msg = "数据库运行时拒绝执行非只读或未授权操作。"
        elif "no such function" in lower_msg:
            code = ErrorCode.DIALECT_INCOMPATIBLE
            msg = "当前数据库方言不支持该 SQL 函数。"
        elif "no such column" in lower_msg:
            code = ErrorCode.UNKNOWN_COLUMN
            msg = "查询引用了不存在的列名。"
        elif "no such table" in lower_msg:
            code = ErrorCode.UNKNOWN_TABLE
            msg = "查询引用了不存在的表名。"
        elif "syntax error" in lower_msg:
            code = ErrorCode.SQL_SYNTAX_ERROR
            msg = "SQL 执行语法错误。"
        else:
            code = ErrorCode.RUNTIME_QUERY_ERROR
            msg = "SQL 执行失败（运行时错误）。"

        return self._handle_structured_error(
            context,
            StructuredError(
                code=code,
                message=msg,
                stage=self.name.value,
                details={"reason": type(exc).__name__},
            ),
        )
