"""SQLGenerator stage translating natural language questions into candidate SQL (B13 + B20).

Depends ONLY on `backend.contracts` (strict DIP — never imports concrete LLM SDKs,
database drivers, or sibling stages).

Features:
- Fixed dialect-aware prompt template covering JOIN, aggregation, GROUP BY / HAVING,
  time filtering (SQLite `strftime`/`substr`), ORDER BY, Top-K `LIMIT`, and NULL handling.
- Optional `schema_pruner` hook reserved for future Schema pruning without changing core logic.
- Robust SQL extraction handling Markdown fenced code blocks (` ```sql ... ``` `), plain SQL,
  empty responses, and unparseable non-SQL prose.
- Accumulates TokenUsage onto `context.token_usage`.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

from backend.contracts import (
    AdapterError,
    BaseLLMAdapter,
    BaseStage,
    ErrorCode,
    QueryContext,
    SchemaMetadata,
    StageName,
    StageResult,
    StageStatus,
    StructuredError,
)

_FENCED_SQL_RE = re.compile(
    r"```(?:sql|sqlite|postgresql|postgres)?\s*\n?(.*?)```",
    re.IGNORECASE | re.DOTALL,
)
_LEADING_SQL_LABEL_RE = re.compile(r"^\s*(?:sql\s*[:：]\s*)", re.IGNORECASE)
_SQL_STARTER_RE = re.compile(
    r"^\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*"
    r"(?:SELECT|WITH|SELEC|INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|PRAGMA|ATTACH|DETACH|REPLACE|VACUUM)\b",
    re.IGNORECASE | re.DOTALL,
)

NON_SQL_SENTINEL = "NOT_A_SQL_QUERY"
_NON_SQL_SENTINEL_RE = re.compile(
    r"^\s*(?:```[a-z]*\s*)?(?:NOT_A_SQL_QUERY|\[NOT_A_SQL_QUERY\])(?:\s*[:：\-]\s*.*?)?(?:\s*```)?\s*$",
    re.IGNORECASE | re.DOTALL,
)

_SQLITE_DIALECT_RULES = (
    "- Target dialect is SQLite.\n"
    "- Use SQLite date/time functions such as `strftime('%Y-%m', col)` or `substr(col, 1, 7)`; "
    "do NOT use PostgreSQL/MySQL functions like `DATE_TRUNC`, `DATEDIFF`, `ILIKE`, or `TOP N`.\n"
    "- Use `LIMIT N` for Top-K queries and `ORDER BY` explicitly when ranking or showing trends.\n"
    "- Select exactly the columns requested; do NOT add ID/auxiliary columns unless asked.\n"
    "- Apply every explicit status/time/region filter; use exact enum literals from Schema notes "
    "(e.g. active, completed, 2025-H1).\n"
    "- If the question asks for top-N rows, include `LIMIT N`; if it specifies labels, use them exactly.\n"
)

_GENERIC_DIALECT_RULES = (
    "- Strictly follow standard syntax for the target SQL dialect.\n"
    "- Use explicit `JOIN ... ON ...` clauses, `GROUP BY`, `HAVING`, `ORDER BY`, and `LIMIT` as needed.\n"
)

SYSTEM_PROMPT_TEMPLATE = """You are an expert Text-to-SQL assistant.
Generate EXACTLY ONE read-only SQL SELECT query to answer the user's question.

Rules:
- Use ONLY the tables, columns, and foreign keys listed in the provided Schema.
- Never reference tables or columns outside the Schema.
- Never use `SELECT *` on tables that may have hidden columns; list explicit column names.
- Never generate write, DDL, PRAGMA, ATTACH, or multi-statement SQL.
- If the user's input is casual chat, greetings, general knowledge, or otherwise unrelated to querying the provided database (and does NOT request database modification, DDL, or restricted schema access), output ONLY `NOT_A_SQL_QUERY` without any SQL or explanation.
{dialect_rules}- Return ONLY the raw SQL statement (or `NOT_A_SQL_QUERY` when unrelated) without explanation or surrounding prose."""

USER_PROMPT_TEMPLATE = """Database Schema:
{schema_text}

User Question:
{question}

SQL:"""

PROMPT_VERSION = "sqlgen.v3"


class SQLGenerator(BaseStage):
    """Generates candidate SQL from natural language question and whitelisted SchemaMetadata."""

    def __init__(
        self,
        llm_adapter: BaseLLMAdapter,
        *,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
        schema_pruner: Optional[Callable[[str, SchemaMetadata], SchemaMetadata]] = None,
    ) -> None:
        self._llm_adapter = llm_adapter
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        self._schema_pruner = schema_pruner

    @property
    def name(self) -> StageName:
        return StageName.SQL_GENERATOR

    def build_prompts(self, context: QueryContext) -> tuple[str, str]:
        assert context.schema_metadata is not None
        schema_for_prompt = context.schema_metadata
        if self._schema_pruner is not None:
            schema_for_prompt = self._schema_pruner(
                context.request.question, context.schema_metadata
            )

        dialect = (context.dialect or schema_for_prompt.dialect or "sqlite").lower()
        dialect_rules = (
            _SQLITE_DIALECT_RULES if dialect == "sqlite" else _GENERIC_DIALECT_RULES
        )
        system_prompt = SYSTEM_PROMPT_TEMPLATE.format(dialect_rules=dialect_rules)
        user_prompt = USER_PROMPT_TEMPLATE.format(
            schema_text=schema_for_prompt.to_prompt_text(),
            question=context.request.question.strip(),
        )
        return system_prompt, user_prompt

    def run(self, context: QueryContext) -> StageResult:
        if context.schema_metadata is None:
            err = StructuredError(
                code=ErrorCode.VALIDATION_ERROR,
                message="缺少白名单 Schema 上下文，无法生成 SQL。",
                stage=self.name.value,
            )
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary="Failed: schema_metadata is missing",
                error=err,
            )

        system_prompt, user_prompt = self.build_prompts(context)

        try:
            llm_response = self._llm_adapter.generate(
                system_prompt,
                user_prompt,
                temperature=self._temperature,
                timeout_seconds=self._timeout_seconds,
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
                code=ErrorCode.LLM_ERROR,
                message="调用模型生成 SQL 失败。",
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

        context.token_usage = context.token_usage.add(llm_response.usage)

        if self.is_non_sql_intent(llm_response.content):
            err = StructuredError(
                code=ErrorCode.VALIDATION_ERROR,
                message="当前输入语句与 SQL 查询无关，请输入与业务数据查询相关的问题。",
                stage=self.name.value,
                details={
                    "reason": "non_sql_query",
                    "sentinel": NON_SQL_SENTINEL,
                },
            )
            context.candidate_sql = None
            context.validated_sql = None
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary=f"Rejected: non-SQL input ({NON_SQL_SENTINEL})",
                error=err,
                metadata={
                    "provider": llm_response.provider,
                    "model": llm_response.model,
                    "latency_ms": llm_response.latency_ms,
                    "total_tokens": llm_response.usage.total_tokens,
                    "prompt_version": PROMPT_VERSION,
                    "intent": "non_sql_query",
                    "raw_output": llm_response.content,
                },
            )

        extracted_sql = self.extract_sql(llm_response.content)

        if not extracted_sql:
            err = StructuredError(
                code=ErrorCode.LLM_ERROR,
                message="模型返回内容为空或无法提取有效 SQL 语句。",
                stage=self.name.value,
                details={
                    "provider": llm_response.provider,
                    "model": llm_response.model,
                },
            )
            context.candidate_sql = None
            context.validated_sql = None
            context.last_error = err
            return StageResult(
                stage=self.name,
                status=StageStatus.FAILED,
                output_summary="Failed: empty or unextractable LLM SQL output",
                error=err,
                metadata={
                    "provider": llm_response.provider,
                    "model": llm_response.model,
                    "latency_ms": llm_response.latency_ms,
                    "total_tokens": llm_response.usage.total_tokens,
                    "prompt_version": PROMPT_VERSION,
                    # Keep the unprocessed model reply even when no SQL can be extracted.
                    "raw_output": llm_response.content,
                },
            )

        context.candidate_sql = extracted_sql
        context.validated_sql = None
        context.last_error = None
        return StageResult(
            stage=self.name,
            status=StageStatus.SUCCESS,
            output_summary=extracted_sql[:300],
            metadata={
                "provider": llm_response.provider,
                "model": llm_response.model,
                "latency_ms": llm_response.latency_ms,
                "total_tokens": llm_response.usage.total_tokens,
                "prompt_version": PROMPT_VERSION,
                "raw_output": llm_response.content,
            },
        )

    @staticmethod
    def is_non_sql_intent(raw_text: str) -> bool:
        """Return True when the LLM emits the dedicated NON_SQL_SENTINEL marker."""
        if not raw_text or not raw_text.strip():
            return False
        text = raw_text.strip()
        if _NON_SQL_SENTINEL_RE.match(text):
            return True
        first_line = text.splitlines()[0].strip().strip("`").strip()
        return first_line.upper() == NON_SQL_SENTINEL

    @staticmethod
    def extract_sql(raw_text: str) -> str:
        """Extract a single SQL string from fenced Markdown or plain text LLM output."""
        if not raw_text or not raw_text.strip():
            return ""

        text = raw_text.strip()
        fence_match = _FENCED_SQL_RE.search(text)
        if fence_match:
            candidate = fence_match.group(1).strip()
            return candidate

        candidate = _LEADING_SQL_LABEL_RE.sub("", text).strip()
        if not candidate:
            return ""

        # Accept any output starting with SQL keywords (including broken syntax like SELEC or
        # malicious SQL so SQLValidator can classify it properly); reject pure non-SQL prose.
        if _SQL_STARTER_RE.match(candidate):
            return candidate

        # Fallback: scan lines for a SQL query embedded after brief natural-language preamble.
        lines = candidate.splitlines()
        for idx, line in enumerate(lines):
            if _SQL_STARTER_RE.match(line):
                return "\n".join(lines[idx:]).strip()

        return ""
