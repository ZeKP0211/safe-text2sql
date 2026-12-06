"""Whitelisted SchemaProvider stage (B12).

Depends ONLY on `backend.contracts` and `backend.config.SchemaPolicy` (strict DIP).
Responsibilities:
1. Queries `BaseDatabaseAdapter.get_schema()` strictly restricted to `policy.allowed_tables`
   and `policy.allowed_columns`.
2. Double-filters returned `SchemaMetadata` against `policy` so forbidden tables, sensitive
   columns, and foreign keys referencing hidden tables are never exposed to downstream stages.
3. Reserves an optional `table_selector` hook for future schema pruning (B20) that can only
   narrow (never widen) the policy whitelist.
"""

from __future__ import annotations

from typing import Callable, Optional

from backend.config.settings import SchemaPolicy
from backend.contracts import (
    AdapterError,
    BaseDatabaseAdapter,
    BaseStage,
    ErrorCode,
    QueryContext,
    SchemaMetadata,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
    TableSchema,
)


class SchemaProvider(BaseStage):
    """Extracts and enforces whitelisted database schema context for LLM prompting."""

    def __init__(
        self,
        db_adapter: BaseDatabaseAdapter,
        policy: SchemaPolicy,
        *,
        table_selector: Optional[Callable[[str, list[str]], list[str]]] = None,
    ) -> None:
        self._db_adapter = db_adapter
        self._policy = policy
        self._table_selector = table_selector

    @property
    def name(self) -> StageName:
        return StageName.SCHEMA_PROVIDER

    def run(self, context: QueryContext) -> StageResult:
        policy_allowed_tables = [
            t for t in self._policy.allowed_tables if self._policy.is_table_allowed(t)
        ]

        selected_tables = list(policy_allowed_tables)
        if self._table_selector is not None:
            requested = self._table_selector(context.request.question, list(policy_allowed_tables))
            requested_lower = {t.lower() for t in requested}
            # Intersect with policy whitelist so a selector can NEVER widen access.
            narrowed = [t for t in policy_allowed_tables if t.lower() in requested_lower]
            if narrowed:
                selected_tables = narrowed

        selected_lower = {t.lower() for t in selected_tables}
        allowed_columns: dict[str, list[str]] = {}
        for tbl, cols in self._policy.allowed_columns.items():
            if tbl.lower() not in selected_lower:
                continue
            allowed_columns[tbl] = [
                c for c in cols if self._policy.is_column_allowed(tbl, c)
            ]

        try:
            raw_schema = self._db_adapter.get_schema(
                allowed_tables=selected_tables,
                allowed_columns=allowed_columns,
            )
        except AdapterError as exc:
            err = exc.error.model_copy(update={"stage": self.name.value})
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary=f"Failed: {err.code.value}",
                error=err,
            )
        except Exception as exc:
            err = StructuredError(
                code=ErrorCode.DATABASE_ERROR,
                message="加载白名单数据库 Schema 失败。",
                stage=self.name.value,
                details={"reason": type(exc).__name__},
            )
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary=f"Failed: {err.code.value}",
                error=err,
            )

        safe_schema = self._enforce_policy_filter(raw_schema)
        context.schema_metadata = safe_schema
        context.dialect = safe_schema.dialect or self._policy.dialect
        context.last_error = None

        return StageResult(
            stage=self.name,
            status=StageStatus.SUCCESS,
            output_summary=(
                f"Loaded {len(safe_schema.allowed_tables)} whitelisted tables "
                f"({', '.join(safe_schema.allowed_tables)})"
            ),
            metadata={
                "dialect": safe_schema.dialect,
                "allowed_tables": list(safe_schema.allowed_tables),
            },
        )

    def _enforce_policy_filter(self, schema: SchemaMetadata) -> SchemaMetadata:
        """Belt-and-suspenders whitelist enforcement on metadata returned by any adapter."""
        safe_tables: list[TableSchema] = []
        safe_allowed_tables: list[str] = []
        safe_allowed_columns: dict[str, list[str]] = {}

        allowed_table_set = {
            t.name.lower() for t in schema.tables if self._policy.is_table_allowed(t.name)
        }

        for tbl in schema.tables:
            if not self._policy.is_table_allowed(tbl.name):
                continue
            safe_cols = [
                col
                for col in tbl.columns
                if self._policy.is_column_allowed(tbl.name, col.name)
            ]
            safe_col_names = {c.name.lower() for c in safe_cols}
            safe_fks = [
                fk
                for fk in tbl.foreign_keys
                if fk.ref_table.lower() in allowed_table_set
                and fk.column.lower() in safe_col_names
                and self._policy.is_column_allowed(fk.ref_table, fk.ref_column)
            ]
            safe_tables.append(
                TableSchema(
                    name=tbl.name,
                    description=tbl.description,
                    columns=safe_cols,
                    foreign_keys=safe_fks,
                )
            )
            safe_allowed_tables.append(tbl.name)
            safe_allowed_columns[tbl.name] = [c.name for c in safe_cols]

        return SchemaMetadata(
            dialect=schema.dialect or self._policy.dialect,
            tables=safe_tables,
            allowed_tables=safe_allowed_tables,
            allowed_columns=safe_allowed_columns,
        )
