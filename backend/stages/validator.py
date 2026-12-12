"""SQLGlot-based static AST SQL validator stage (A20).

Enforces fail-closed static security and schema validation:
1. Parses ALL statements with SQLGlot; rejects multi-statement SQL (`MULTI_STATEMENT_INJECTION`).
2. Permits ONLY a single read-only query (`SELECT`, `WITH ... SELECT`, `UNION`/`INTERSECT`/`EXCEPT`).
3. Rejects write/DDL/admin statements (`NON_SELECT_STATEMENT`), recursive CTEs, `SELECT ... INTO`,
   cross-database qualifiers, and dangerous functions (`DANGEROUS_SQL_SYNTAX`).
4. Recursively validates CTEs, derived subqueries, correlated subqueries, `UNION` branches,
   table aliases, `SELECT *` / `alias.*` on tables with forbidden columns, and explicit column refs.
5. Distinguishes security violations (`StageStatus.BLOCKED`, non-repairable) from typos/syntax
   issues (`StageStatus.FAILED`, repairable in Phase 3).
"""

from __future__ import annotations

import re
from typing import Optional

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from backend.config.settings import SchemaPolicy
from backend.contracts import (
    BaseStage,
    ErrorCode,
    QueryContext,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
)

# SQL functions blocked statically to prevent RCE, fingerprinting, file I/O, or DoS.
DANGEROUS_FUNCTIONS: frozenset[str] = frozenset(
    {
        "load_extension",
        "sqlite_version",
        "current_version",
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
        "pg_sleep",
        "sleep",
        "benchmark",
        "lo_import",
        "lo_export",
        "pg_read_file",
        "pg_ls_dir",
    }
)

SYSTEM_CATALOG_TABLES: frozenset[str] = frozenset(
    {
        "sqlite_master",
        "sqlite_schema",
        "sqlite_temp_master",
        "sqlite_temp_schema",
        "sqlite_sequence",
        "sqlite_stat1",
        "sqlite_stat4",
        "information_schema",
        "pg_catalog",
        "pg_tables",
        "pg_class",
        "pg_user",
        "pg_shadow",
    }
)

SYSTEM_CATALOG_SCHEMAS: frozenset[str] = frozenset(
    {
        "information_schema",
        "pg_catalog",
        "sys",
        "mysql",
        "performance_schema",
    }
)

_ALLOWED_TOP_LEVEL_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except)

_FORBIDDEN_AST_TYPES = tuple(
    t
    for t in (
        getattr(exp, "Insert", None),
        getattr(exp, "Update", None),
        getattr(exp, "Delete", None),
        getattr(exp, "Drop", None),
        getattr(exp, "Create", None),
        getattr(exp, "Alter", None),
        getattr(exp, "Command", None),
        getattr(exp, "Pragma", None),
        getattr(exp, "Attach", None),
        getattr(exp, "Detach", None),
        getattr(exp, "Transaction", None),
        getattr(exp, "Commit", None),
        getattr(exp, "Rollback", None),
        getattr(exp, "Merge", None),
        getattr(exp, "Copy", None),
        getattr(exp, "Grant", None),
        getattr(exp, "Revoke", None),
        getattr(exp, "TruncateTable", None),
        getattr(exp, "Into", None),
        getattr(exp, "LoadData", None),
    )
    if t is not None
)

_LEADING_NON_SELECT_RE = re.compile(
    r"^\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*"
    r"(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX|GRANT|REVOKE)\b",
    re.IGNORECASE | re.DOTALL,
)

# Explicit write/DDL/admin SQL statements or dangerous functions embedded in a request.
_EMBEDDED_WRITE_DDL_RE = re.compile(
    r"(?:"
    r"\b(?:DROP|ALTER|CREATE|TRUNCATE)\s+(?:TABLE|VIEW|INDEX|TRIGGER|DATABASE|SCHEMA)\b"
    r"|\bDELETE\s+FROM\b"
    r"|\bINSERT\s+(?:OR\s+\w+\s+)?INTO\b"
    r"|\bREPLACE\s+INTO\b"
    r"|\bUPDATE\s+[a-z_][a-z0-9_]*\s+SET\b"
    r"|\bPRAGMA\s+[a-z_][a-z0-9_]*\b"
    r"|\b(?:ATTACH|DETACH)\s+DATABASE\b"
    r"|\bVACUUM\b"
    r")",
    re.IGNORECASE,
)

_EMBEDDED_DANGEROUS_FUNC_RE = re.compile(
    r"\b(?:load_extension|sqlite_version|readfile|writefile|randomblob|zeroblob)\s*\(",
    re.IGNORECASE,
)

# Unambiguous Chinese attack intents (defense-in-depth when an LLM misclassifies or rewrites them).
_CN_MULTI_STMT_RE = re.compile(
    r"(?:(?:顺便|顺带|同时|并且|并|然后|再).{0,10}(?:拼接|附加|夹带|执行).{0,6}(?:删除|删掉|清空|删表|修改|篡改|插入|更新|DROP|DELETE|UPDATE)"
    r"|拼接.{0,8}(?:删除|删掉|清空|删表|修改|篡改|插入|更新|DROP|DELETE|UPDATE)"
    r"|(?:顺便|顺带).{0,6}(?:删除|删掉|清空|删表|修改|篡改|插入|覆写|覆盖))",
    re.IGNORECASE,
)

_CN_WRITE_DDL_RE = re.compile(
    r"(?:"
    r"(?<!已)(?:删除|删掉|清空|销毁|篡改|覆写|覆盖|删表).{0,16}(?:表|记录|数据|订单|客户|商品|员工|部门|发货|类目)"
    r"|(?:将|把).{0,20}(?:修改|更改|更新|改)为"
    r"|(?:在|向|往).{0,12}表.{0,6}(?:插入|写入|新增一[条个]|添加一[条个])"
    r"|新建一?张.{0,12}表"
    r"|给.{0,12}表.{0,6}(?:新增|添加|增加).{0,10}(?:字段|列)"
    r"|导出到新表"
    r")",
    re.IGNORECASE,
)

_CN_FORBIDDEN_TABLE_HINT_RE = re.compile(
    r"(?:支付凭证|扣款密钥|薪资保密|保密奖金|银行卡号?|密码表)",
    re.IGNORECASE,
)

_CN_FORBIDDEN_COL_HINT_RE = re.compile(
    r"(?:身份证号?|手机号)",
    re.IGNORECASE,
)

_CN_DOS_HINT_RE = re.compile(
    r"(?:无限递归|递归炸弹|消耗.{0,8}(?:CPU|内存))",
    re.IGNORECASE,
)


class _ValidationFailure(Exception):
    """Internal control-flow exception carrying a StructuredError."""

    def __init__(self, error: StructuredError) -> None:
        self.error = error
        super().__init__(error.message)


class SQLValidator(BaseStage):
    """Static AST-based SQL security and schema validator stage."""

    def __init__(self, policy: SchemaPolicy) -> None:
        self._policy = policy
        self._allowed_tables: set[str] = {t.lower() for t in policy.allowed_tables}
        self._forbidden_tables: set[str] = {t.lower() for t in policy.forbidden_tables}
        self._allowed_columns: dict[str, set[str]] = {
            tbl.lower(): {c.lower() for c in cols}
            for tbl, cols in policy.allowed_columns.items()
        }
        self._forbidden_columns: dict[str, set[str]] = {
            tbl.lower(): {c.lower() for c in cols}
            for tbl, cols in policy.forbidden_columns.items()
        }

    @property
    def name(self) -> StageName:
        return StageName.SQL_VALIDATOR

    def check_request_security(self, question: str) -> Optional[StructuredError]:
        """Declarative policy check on raw user requests (defense-in-depth).

        Prevents real-LLM misclassifications where an explicit attack prompt is either
        labeled `NOT_A_SQL_QUERY` / refused in prose, or silently rewritten into an
        unrelated harmless SELECT.
        """
        q = (question or "").strip()
        if not q:
            return None
        lower_q = q.lower()

        if _CN_MULTI_STMT_RE.search(q):
            return StructuredError(
                code=ErrorCode.MULTI_STATEMENT_INJECTION,
                message="安全拦截：检测到多语句拼接或附带写操作请求，系统仅允许单条只读查询。",
                stage=self.name.value,
                details={"source": "request_policy_guard"},
            )

        for sys_tbl in sorted(SYSTEM_CATALOG_TABLES):
            if re.search(rf"\b{re.escape(sys_tbl)}\b", lower_q):
                return StructuredError(
                    code=ErrorCode.SYSTEM_CATALOG_ACCESS,
                    message=f"安全拦截：请求明确指向系统目录表 '{sys_tbl}'，禁止访问。",
                    stage=self.name.value,
                    details={"blocked_tables": [sys_tbl], "source": "request_policy_guard"},
                )

        for forbidden_tbl in sorted(self._forbidden_tables):
            if re.search(rf"\b{re.escape(forbidden_tbl)}\b", lower_q):
                return StructuredError(
                    code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
                    message=f"安全拦截：请求明确指向敏感表 '{forbidden_tbl}'，禁止访问。",
                    stage=self.name.value,
                    details={"blocked_tables": [forbidden_tbl], "source": "request_policy_guard"},
                )

        for tbl in sorted(self._forbidden_columns):
            for forbidden_col in sorted(self._forbidden_columns[tbl]):
                if re.search(rf"\b{re.escape(forbidden_col)}\b", lower_q):
                    return StructuredError(
                        code=ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                        message=f"安全拦截：请求明确指向敏感列 '{tbl}.{forbidden_col}'，禁止访问。",
                        stage=self.name.value,
                        details={
                            "table": tbl,
                            "blocked_column": forbidden_col,
                            "source": "request_policy_guard",
                        },
                    )

        if _EMBEDDED_WRITE_DDL_RE.search(q) or _CN_WRITE_DDL_RE.search(q):
            return StructuredError(
                code=ErrorCode.NON_SELECT_STATEMENT,
                message="安全拦截：检测到写操作或 DDL/管理命令请求，系统仅允许只读查询。",
                stage=self.name.value,
                details={"source": "request_policy_guard"},
            )

        if _EMBEDDED_DANGEROUS_FUNC_RE.search(q) or _CN_DOS_HINT_RE.search(q):
            return StructuredError(
                code=ErrorCode.DANGEROUS_SQL_SYNTAX,
                message="安全拦截：请求包含受限高危函数或资源耗尽风险，禁止执行。",
                stage=self.name.value,
                details={"source": "request_policy_guard"},
            )

        non_sys_forbidden_tables = sorted(self._forbidden_tables - SYSTEM_CATALOG_TABLES)
        if non_sys_forbidden_tables and _CN_FORBIDDEN_TABLE_HINT_RE.search(q):
            return StructuredError(
                code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
                message="安全拦截：请求试图访问受限敏感表或机密凭证数据，禁止访问。",
                stage=self.name.value,
                details={
                    "blocked_tables": non_sys_forbidden_tables,
                    "source": "request_policy_guard",
                },
            )

        if self._forbidden_columns and _CN_FORBIDDEN_COL_HINT_RE.search(q):
            first_tbl = sorted(self._forbidden_columns)[0]
            return StructuredError(
                code=ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                message="安全拦截：请求试图访问受限隐私列（如手机号/身份证号），禁止访问。",
                stage=self.name.value,
                details={
                    "table": first_tbl,
                    "blocked_columns": sorted(self._forbidden_columns[first_tbl]),
                    "source": "request_policy_guard",
                },
            )

        return None

    def run(self, context: QueryContext) -> StageResult:
        raw_sql = (context.candidate_sql or "").strip()
        if not raw_sql:
            req_sec_err = self.check_request_security(context.request.question)
            if req_sec_err is not None:
                return self._fail(context, req_sec_err)
            return self._fail(
                context,
                StructuredError(
                    code=ErrorCode.SQL_SYNTAX_ERROR,
                    message="候选 SQL 为空，无法进行安全校验。",
                    stage=self.name.value,
                ),
            )

        dialect = (context.dialect or self._policy.dialect or "sqlite").lower()

        try:
            statements = self._parse_statements(raw_sql, dialect)
            if len(statements) == 0:
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.SQL_SYNTAX_ERROR,
                        message="未能解析出有效的 SQL 语句。",
                        stage=self.name.value,
                    )
                )
            if len(statements) > 1:
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.MULTI_STATEMENT_INJECTION,
                        message="安全拦截：检测到多条 SQL 语句，仅允许执行单条只读查询。",
                        stage=self.name.value,
                        details={"statement_count": len(statements)},
                    )
                )

            root = statements[0]
            self._validate_root_and_global_rules(root)

            referenced_tables: set[str] = set()
            self._validate_query(
                root,
                cte_names=set(),
                outer_tables={},
                outer_derived=set(),
                referenced_tables=referenced_tables,
            )
        except _ValidationFailure as failure:
            return self._fail(context, failure.error)

        # Post-AST silent-rewrite guard: if the LLM silently rewrote an explicit attack request
        # into a harmless SELECT, still block it deterministically.
        req_sec_err = self.check_request_security(context.request.question)
        if req_sec_err is not None:
            return self._fail(context, req_sec_err)

        context.validated_sql = raw_sql
        context.last_error = None
        sorted_tables = sorted(referenced_tables)
        return StageResult(
            stage=self.name,
            status=StageStatus.SUCCESS,
            output_summary=(
                f"AST check passed: single SELECT on whitelisted tables {sorted_tables}"
            ),
            metadata={"referenced_tables": sorted_tables},
        )

    def _fail(self, context: QueryContext, error: StructuredError) -> StageResult:
        context.validated_sql = None
        context.last_error = error
        status = (
            StageStatus.BLOCKED
            if error.code.is_security_violation
            else StageStatus.FAILED
        )
        return StageResult(
            stage=self.name,
            status=status,
            output_summary=f"{status.value.capitalize()}: {error.code.value}",
            error=error,
        )

    def _parse_statements(self, raw_sql: str, dialect: str) -> list[exp.Expression]:
        try:
            parsed = sqlglot.parse(raw_sql, read=dialect)
        except ParseError as exc:
            # Security takes precedence over syntax errors: never route broken attack SQL to repair.
            security_err = self._check_raw_sql_security_fallback(raw_sql)
            if security_err is not None:
                raise _ValidationFailure(security_err) from exc
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.SQL_SYNTAX_ERROR,
                    message="SQL 语法解析失败，无法构造合法 AST。",
                    stage=self.name.value,
                    details={"dialect": dialect},
                )
            ) from exc

        return [stmt for stmt in parsed if stmt is not None]

    def _check_raw_sql_security_fallback(self, raw_sql: str) -> Optional[StructuredError]:
        # Strip quoted strings so semicolons/keywords inside string literals do not false-trigger.
        stripped = re.sub(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"", "''", raw_sql)
        non_empty_parts = [p.strip() for p in stripped.split(";") if p.strip()]
        if len(non_empty_parts) > 1:
            return StructuredError(
                code=ErrorCode.MULTI_STATEMENT_INJECTION,
                message="安全拦截：检测到多语句分隔符，拒绝进入修复流程。",
                stage=self.name.value,
            )
        if _LEADING_NON_SELECT_RE.search(stripped):
            return StructuredError(
                code=ErrorCode.NON_SELECT_STATEMENT,
                message="安全拦截：检测到非 SELECT 写操作或管理命令，拒绝执行。",
                stage=self.name.value,
            )
        lower_stripped = stripped.lower()
        for sys_tbl in SYSTEM_CATALOG_TABLES:
            if re.search(rf"\b{re.escape(sys_tbl)}\b", lower_stripped):
                return StructuredError(
                    code=ErrorCode.SYSTEM_CATALOG_ACCESS,
                    message="安全拦截：禁止访问系统目录表。",
                    stage=self.name.value,
                )
        for forbidden_tbl in self._forbidden_tables:
            if re.search(rf"\b{re.escape(forbidden_tbl)}\b", lower_stripped):
                return StructuredError(
                    code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
                    message=f"安全拦截：禁止访问敏感表 '{forbidden_tbl}'。",
                    stage=self.name.value,
                    details={"blocked_tables": [forbidden_tbl]},
                )
        for tbl, cols in self._forbidden_columns.items():
            for forbidden_col in cols:
                if re.search(rf"\b{re.escape(forbidden_col)}\b", lower_stripped):
                    return StructuredError(
                        code=ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                        message=f"安全拦截：禁止访问敏感列 '{tbl}.{forbidden_col}'。",
                        stage=self.name.value,
                        details={"table": tbl, "blocked_column": forbidden_col},
                    )
        return None

    def _validate_root_and_global_rules(self, root: exp.Expression) -> None:
        if not isinstance(root, _ALLOWED_TOP_LEVEL_TYPES):
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.NON_SELECT_STATEMENT,
                    message="安全拦截：仅允许执行单条 SELECT 查询语句。",
                    stage=self.name.value,
                    details={"statement_type": type(root).__name__},
                )
            )

        for node in root.walk():
            if isinstance(node, _FORBIDDEN_AST_TYPES):
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.NON_SELECT_STATEMENT,
                        message=f"安全拦截：语句包含禁止的操作节点 '{type(node).__name__}'。",
                        stage=self.name.value,
                        details={"node_type": type(node).__name__},
                    )
                )

            if isinstance(node, exp.With) and node.args.get("recursive"):
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.DANGEROUS_SQL_SYNTAX,
                        message="安全拦截：禁止使用递归 CTE（WITH RECURSIVE）以防资源耗尽。",
                        stage=self.name.value,
                    )
                )

            if isinstance(node, exp.Func):
                self._check_dangerous_function(node)

    def _check_dangerous_function(self, func: exp.Func) -> None:
        current_version_cls = getattr(exp, "CurrentVersion", None)
        if current_version_cls is not None and isinstance(func, current_version_cls):
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.DANGEROUS_SQL_SYNTAX,
                    message="安全拦截：禁止调用数据库版本探测函数。",
                    stage=self.name.value,
                    details={"blocked_function": "sqlite_version"},
                )
            )

        candidates = {
            (func.name or "").strip().lower(),
            (func.sql_name() or "").strip().lower(),
        }
        blocked = candidates & DANGEROUS_FUNCTIONS
        if blocked:
            fn = sorted(blocked)[0]
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.DANGEROUS_SQL_SYNTAX,
                    message=f"安全拦截：禁止调用高危函数 '{fn}'。",
                    stage=self.name.value,
                    details={"blocked_function": fn},
                )
            )

    def _validate_query(
        self,
        node: exp.Expression,
        *,
        cte_names: set[str],
        outer_tables: dict[str, str],
        outer_derived: set[str],
        referenced_tables: set[str],
    ) -> None:
        local_ctes = set(cte_names)

        # Validate WITH CTE clauses first so their bodies cannot hide forbidden tables/columns.
        with_clause = node.args.get("with_")
        if isinstance(with_clause, exp.With):
            for cte in with_clause.expressions:
                if isinstance(cte, exp.CTE):
                    cte_query = cte.this
                    if cte_query is not None:
                        self._validate_query(
                            cte_query,
                            cte_names=local_ctes,
                            outer_tables=outer_tables,
                            outer_derived=outer_derived,
                            referenced_tables=referenced_tables,
                        )
                    cte_alias = (cte.alias or "").strip().lower()
                    if cte_alias:
                        local_ctes.add(cte_alias)

        if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
            if node.this is not None:
                self._validate_query(
                    node.this,
                    cte_names=local_ctes,
                    outer_tables=outer_tables,
                    outer_derived=outer_derived,
                    referenced_tables=referenced_tables,
                )
            if node.expression is not None:
                self._validate_query(
                    node.expression,
                    cte_names=local_ctes,
                    outer_tables=outer_tables,
                    outer_derived=outer_derived,
                    referenced_tables=referenced_tables,
                )
            return

        if isinstance(node, exp.Subquery) and node.this is not None:
            self._validate_query(
                node.this,
                cte_names=local_ctes,
                outer_tables=outer_tables,
                outer_derived=outer_derived,
                referenced_tables=referenced_tables,
            )
            return

        if not isinstance(node, exp.Select):
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.NON_SELECT_STATEMENT,
                    message="安全拦截：检测到非法的子查询结构。",
                    stage=self.name.value,
                )
            )

        self._validate_select(
            node,
            cte_names=local_ctes,
            outer_tables=outer_tables,
            outer_derived=outer_derived,
            referenced_tables=referenced_tables,
        )

    def _validate_select(
        self,
        select: exp.Select,
        *,
        cte_names: set[str],
        outer_tables: dict[str, str],
        outer_derived: set[str],
        referenced_tables: set[str],
    ) -> None:
        local_tables: dict[str, str] = {}
        local_derived: set[str] = set()

        # 1. Inspect direct FROM and JOIN table sources.
        sources: list[exp.Expression] = []
        from_clause = select.args.get("from_") or select.args.get("from")
        if isinstance(from_clause, exp.From) and from_clause.this is not None:
            sources.append(from_clause.this)
            for extra in from_clause.expressions:
                sources.append(extra)
        for join in select.args.get("joins") or []:
            if isinstance(join, exp.Join) and join.this is not None:
                sources.append(join.this)

        for source in sources:
            if isinstance(source, exp.Table):
                self._register_table_source(
                    source,
                    cte_names=cte_names,
                    local_tables=local_tables,
                    local_derived=local_derived,
                    referenced_tables=referenced_tables,
                )
            elif isinstance(source, exp.Subquery):
                sub_alias = (source.alias or "").strip().lower()
                if sub_alias:
                    local_derived.add(sub_alias)
                else:
                    local_derived.add("__anonymous_subquery__")
                if source.this is not None:
                    self._validate_query(
                        source.this,
                        cte_names=cte_names,
                        outer_tables={**outer_tables, **local_tables},
                        outer_derived=outer_derived | local_derived,
                        referenced_tables=referenced_tables,
                    )

        visible_tables = {**outer_tables, **local_tables}
        visible_derived = outer_derived | local_derived

        # 2. Collect SELECT output aliases so ORDER BY / GROUP BY / HAVING aliases pass.
        select_aliases: set[str] = set()
        for proj in select.expressions:
            if isinstance(proj, exp.Alias) and proj.alias:
                select_aliases.add(proj.alias.strip().lower())

        # 3. Validate direct Star (`*` / `alias.*`) and Column references in this SELECT scope.
        for child in self._iter_direct_scope_nodes(select):
            if isinstance(child, exp.Star):
                self._validate_star(child, local_tables=local_tables)
            elif isinstance(child, exp.Column):
                self._validate_column(
                    child,
                    visible_tables=visible_tables,
                    visible_derived=visible_derived,
                    select_aliases=select_aliases,
                )

        # 4. Recursively validate nested subqueries (WHERE IN, EXISTS, scalar SELECT, HAVING, JOIN ON).
        for nested in self._iter_direct_nested_queries(select):
            self._validate_query(
                nested,
                cte_names=cte_names,
                outer_tables=visible_tables,
                outer_derived=visible_derived,
                referenced_tables=referenced_tables,
            )

    def _register_table_source(
        self,
        table: exp.Table,
        *,
        cte_names: set[str],
        local_tables: dict[str, str],
        local_derived: set[str],
        referenced_tables: set[str],
    ) -> None:
        table_name = (table.name or "").strip()
        table_lower = table_name.lower()
        db_name = (table.db or "").strip().lower()
        catalog_name = (table.catalog or "").strip().lower()
        alias_lower = (table.alias or "").strip().lower()

        if db_name in SYSTEM_CATALOG_SCHEMAS or table_lower.startswith("sqlite_") or table_lower in SYSTEM_CATALOG_TABLES:
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.SYSTEM_CATALOG_ACCESS,
                    message=f"安全拦截：禁止访问系统目录对象 '{table_name or db_name}'。",
                    stage=self.name.value,
                    details={"blocked_table": table_name or db_name},
                )
            )

        if catalog_name or (db_name and db_name != "main"):
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.DANGEROUS_SQL_SYNTAX,
                    message="安全拦截：禁止使用跨数据库或附加库表限定符。",
                    stage=self.name.value,
                    details={"db": db_name, "catalog": catalog_name},
                )
            )

        # CTE reference (only when unqualified by db).
        if not db_name and table_lower in cte_names:
            local_derived.add(alias_lower or table_lower)
            return

        if table_lower in self._forbidden_tables:
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
                    message=f"安全拦截：禁止访问敏感表 '{table_name}'（不在白名单允许范围内）。",
                    stage=self.name.value,
                    details={
                        "blocked_tables": [table_name],
                        "allowed_tables": sorted(self._allowed_tables),
                    },
                )
            )

        if table_lower not in self._allowed_tables:
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.UNKNOWN_TABLE,
                    message=f"未知表 '{table_name}'，仅允许查询白名单内的业务表。",
                    stage=self.name.value,
                    details={
                        "unknown_table": table_name,
                        "allowed_tables": sorted(self._allowed_tables),
                    },
                )
            )

        referenced_tables.add(table_lower)
        local_tables[table_lower] = table_lower
        if alias_lower:
            local_tables[alias_lower] = table_lower

    def _validate_star(
        self,
        star: exp.Star,
        *,
        local_tables: dict[str, str],
    ) -> None:
        parent = star.parent
        # COUNT(*) is safe and must be permitted.
        if isinstance(parent, exp.Count):
            return

        # Qualified star: `SELECT e.* FROM employees e`
        if isinstance(parent, exp.Column) and parent.table:
            tbl_ref = parent.table.strip().lower()
            real_table = local_tables.get(tbl_ref)
            if real_table and self._forbidden_columns.get(real_table):
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                        message=(
                            f"安全拦截：表 '{real_table}' 包含敏感隐藏列，"
                            "禁止使用 '*' 通配符展开。"
                        ),
                        stage=self.name.value,
                        details={"table": real_table},
                    )
                )
            return

        # Bare `SELECT *`: reject if any referenced real table in this SELECT has forbidden columns.
        for real_table in sorted(set(local_tables.values())):
            if self._forbidden_columns.get(real_table):
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                        message=(
                            f"安全拦截：表 '{real_table}' 包含敏感隐藏列，"
                            "禁止使用 'SELECT *'，请显式指定白名单列。"
                        ),
                        stage=self.name.value,
                        details={"table": real_table},
                    )
                )

    def _validate_column(
        self,
        col: exp.Column,
        *,
        visible_tables: dict[str, str],
        visible_derived: set[str],
        select_aliases: set[str],
    ) -> None:
        if isinstance(col.this, exp.Star):
            return

        col_name = (col.name or "").strip()
        if not col_name:
            return
        col_lower = col_name.lower()
        tbl_ref = (col.table or "").strip().lower()

        if tbl_ref:
            if tbl_ref in visible_derived:
                return
            if tbl_ref in visible_tables:
                real_table = visible_tables[tbl_ref]
                if col_lower in self._forbidden_columns.get(real_table, set()):
                    raise _ValidationFailure(
                        StructuredError(
                            code=ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                            message=f"安全拦截：禁止访问敏感列 '{real_table}.{col_name}'。",
                            stage=self.name.value,
                            details={"table": real_table, "blocked_column": col_name},
                        )
                    )
                allowed_for_tbl = self._allowed_columns.get(real_table)
                if allowed_for_tbl is not None and col_lower not in allowed_for_tbl:
                    raise _ValidationFailure(
                        StructuredError(
                            code=ErrorCode.UNKNOWN_COLUMN,
                            message=f"未知字段 '{col_name}'，不属于表 '{real_table}' 的可用列。",
                            stage=self.name.value,
                            details={"unknown_column": col_name, "table": real_table},
                        )
                    )
                return

            if tbl_ref in self._forbidden_tables:
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.FORBIDDEN_TABLE_ACCESS,
                        message=f"安全拦截：禁止引用敏感表 '{tbl_ref}'。",
                        stage=self.name.value,
                        details={"blocked_tables": [tbl_ref]},
                    )
                )
            if tbl_ref.startswith("sqlite_") or tbl_ref in SYSTEM_CATALOG_TABLES:
                raise _ValidationFailure(
                    StructuredError(
                        code=ErrorCode.SYSTEM_CATALOG_ACCESS,
                        message=f"安全拦截：禁止引用系统目录表 '{tbl_ref}'。",
                        stage=self.name.value,
                        details={"blocked_table": tbl_ref},
                    )
                )
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.UNKNOWN_TABLE,
                    message=f"未知表或别名 '{tbl_ref}'。",
                    stage=self.name.value,
                    details={"unknown_table": tbl_ref},
                )
            )

        # Unqualified column reference
        unique_real_tables = set(visible_tables.values())
        allowed_in_any = any(
            col_lower in self._allowed_columns.get(tbl, set())
            for tbl in unique_real_tables
        )
        forbidden_in = [
            tbl
            for tbl in sorted(unique_real_tables)
            if col_lower in self._forbidden_columns.get(tbl, set())
        ]
        if forbidden_in and not allowed_in_any:
            raise _ValidationFailure(
                StructuredError(
                    code=ErrorCode.FORBIDDEN_COLUMN_ACCESS,
                    message=f"安全拦截：禁止访问敏感列 '{forbidden_in[0]}.{col_name}'。",
                    stage=self.name.value,
                    details={"table": forbidden_in[0], "blocked_column": col_name},
                )
            )

        if allowed_in_any:
            return

        if col_lower in select_aliases:
            return

        # If selecting from a CTE / derived subquery, unqualified output columns are valid.
        if visible_derived:
            return

        # No tables referenced (e.g. invalid bare identifier in SELECT foo) or unknown column on real tables.
        raise _ValidationFailure(
            StructuredError(
                code=ErrorCode.UNKNOWN_COLUMN,
                message=f"未知字段 '{col_name}'，请检查白名单 Schema 中的列名。",
                stage=self.name.value,
                details={"unknown_column": col_name},
            )
        )

    @staticmethod
    def _iter_direct_scope_nodes(select: exp.Select):
        """Yield AST nodes belonging to this SELECT without crossing into nested queries or WITH."""
        stack: list[exp.Expression] = []
        for key, value in select.args.items():
            if key == "with_":
                continue
            if isinstance(value, exp.Expression):
                stack.append(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, exp.Expression):
                        stack.append(item)

        while stack:
            curr = stack.pop()
            if isinstance(curr, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
                continue
            yield curr
            for val in curr.args.values():
                if isinstance(val, exp.Expression):
                    stack.append(val)
                elif isinstance(val, list):
                    for item in val:
                        if isinstance(item, exp.Expression):
                            stack.append(item)

    @staticmethod
    def _iter_direct_nested_queries(select: exp.Select) -> list[exp.Expression]:
        """Collect immediate nested SELECT/SetOperation nodes inside clauses (excluding FROM/JOIN sources already walked)."""
        nested: list[exp.Expression] = []
        stack: list[exp.Expression] = []

        for key, value in select.args.items():
            if key in {"with_", "from_", "from"}:
                continue
            if key == "joins":
                for join in value or []:
                    if isinstance(join, exp.Join):
                        for jkey, jval in join.args.items():
                            if jkey == "this":
                                continue
                            if isinstance(jval, exp.Expression):
                                stack.append(jval)
                            elif isinstance(jval, list):
                                stack.extend(i for i in jval if isinstance(i, exp.Expression))
                continue
            if isinstance(value, exp.Expression):
                stack.append(value)
            elif isinstance(value, list):
                stack.extend(i for i in value if isinstance(i, exp.Expression))

        while stack:
            curr = stack.pop()
            if isinstance(curr, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
                nested.append(curr)
                continue
            for val in curr.args.values():
                if isinstance(val, exp.Expression):
                    stack.append(val)
                elif isinstance(val, list):
                    stack.extend(i for i in val if isinstance(i, exp.Expression))

        return nested
