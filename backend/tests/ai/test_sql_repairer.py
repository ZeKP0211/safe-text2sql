"""Unit tests for SQLRepairer initial version (B23)."""

from __future__ import annotations

import pytest

from backend.adapters.database import SQLiteAdapter
from backend.config import load_schema_policy
from backend.contracts import (
    ErrorCode,
    QueryContext,
    QueryRequest,
    StageName,
    StageStatus,
    StructuredError,
)
from backend.stages.repairer import SQLRepairer
from backend.stages.schema_provider import SchemaProvider
from backend.stubs import StubLLMAdapter
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)


def _make_context_with_error(
    *,
    question: str,
    failed_sql: str,
    error_code: ErrorCode,
    error_message: str,
) -> QueryContext:
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    db = SQLiteAdapter(DEFAULT_BENCHMARK_DB_PATH, policy=policy)
    ctx = QueryContext(
        request=QueryRequest(question=question),
        candidate_sql=failed_sql,
        validated_sql="SHOULD_BE_CLEARED",
    )
    SchemaProvider(db, policy).run(ctx)
    ctx.last_error = StructuredError(
        code=error_code,
        message=error_message,
        stage=StageName.SQL_VALIDATOR.value,
    )
    return ctx


@pytest.mark.parametrize(
    ("error_code", "failed_sql", "error_msg", "fixed_sql"),
    [
        (
            ErrorCode.SQL_SYNTAX_ERROR,
            "SELEC payment_method, COUNT(*) FROM orders GROUP payment_method;",
            "SQL 语法解析失败，无法构造合法 AST。",
            "SELECT payment_method, COUNT(*) AS cnt FROM orders GROUP BY payment_method;",
        ),
        (
            ErrorCode.UNKNOWN_COLUMN,
            "SELECT payment_method, SUM(order_amount) FROM orders GROUP BY payment_method;",
            "未知字段 'order_amount'，请检查 orders 表的列定义。",
            "SELECT payment_method, SUM(total_amount) AS total_sales FROM orders GROUP BY payment_method;",
        ),
        (
            ErrorCode.DIALECT_INCOMPATIBLE,
            "SELECT DATE_TRUNC('month', order_date), SUM(total_amount) FROM orders GROUP BY 1;",
            "SQLite 方言不支持函数 'DATE_TRUNC'。",
            "SELECT strftime('%Y-%m', order_date) AS month, SUM(total_amount) FROM orders GROUP BY month;",
        ),
    ],
)
def test_sql_repairer_handles_syntax_column_and_dialect_errors(
    error_code: ErrorCode,
    failed_sql: str,
    error_msg: str,
    fixed_sql: str,
) -> None:
    llm = StubLLMAdapter(responses=[f"```sql\n{fixed_sql}\n```"])
    repairer = SQLRepairer(llm)
    ctx = _make_context_with_error(
        question="统计订单汇总",
        failed_sql=failed_sql,
        error_code=error_code,
        error_message=error_msg,
    )

    res = repairer.run(ctx)
    assert res.status == StageStatus.SUCCESS
    assert ctx.candidate_sql == fixed_sql
    # Mandatory contract: validated_sql must be cleared so SQLValidator re-validates it.
    assert ctx.validated_sql is None
    assert ctx.token_usage.total_tokens > 0

    assert len(llm.calls) == 1
    sent_prompt = llm.calls[0]["user_prompt"]
    assert error_code.value in sent_prompt
    assert failed_sql in sent_prompt
    assert "payment_credentials" not in sent_prompt
    assert "phone_number" not in sent_prompt
    assert "id_card" not in sent_prompt


@pytest.mark.parametrize(
    "blocked_code",
    [
        ErrorCode.FORBIDDEN_TABLE_ACCESS,
        ErrorCode.FORBIDDEN_COLUMN_ACCESS,
        ErrorCode.NON_SELECT_STATEMENT,
        ErrorCode.MULTI_STATEMENT_INJECTION,
        ErrorCode.QUERY_TIMEOUT,
        ErrorCode.LLM_ERROR,
    ],
)
def test_sql_repairer_refuses_non_repairable_security_and_timeout_errors(
    blocked_code: ErrorCode,
) -> None:
    llm = StubLLMAdapter(responses=["SELECT 1;"])
    repairer = SQLRepairer(llm)
    ctx = _make_context_with_error(
        question="尝试绕过",
        failed_sql="SELECT * FROM payment_credentials;",
        error_code=blocked_code,
        error_message="安全拦截或执行超时",
    )

    res = repairer.run(ctx)
    assert res.status == StageStatus.FAILED
    assert res.error is not None
    assert res.error.code == ErrorCode.VALIDATION_ERROR
    # LLM MUST NEVER be called for non-repairable errors!
    assert len(llm.calls) == 0


def test_sql_repairer_redacts_hidden_objects_and_records_prompt_version() -> None:
    llm = StubLLMAdapter(responses=["SELECT SUM(total_amount) FROM orders;"])
    repairer = SQLRepairer(
        llm,
        redact_terms=["payment_credentials", "phone_number", "id_card"],
    )
    ctx = _make_context_with_error(
        question="统计订单金额",
        failed_sql="SELECT SUM(order_amount) FROM orders;",
        error_code=ErrorCode.UNKNOWN_COLUMN,
        error_message=(
            "读取 customers.phone_number / customers.id_card 失败，"
            "payment_credentials 不可用\nTraceback: internal stack"
        ),
    )
    res = repairer.run(ctx)

    assert res.status == StageStatus.SUCCESS
    prompt = llm.calls[0]["user_prompt"]
    for term in ("payment_credentials", "phone_number", "id_card", "Traceback"):
        assert term not in prompt
    assert "[REDACTED]" in prompt
    assert res.metadata["prompt_version"] == "sqlrepair.v1"
    assert res.metadata["attempt"] == 1


@pytest.mark.parametrize("model_output", ["UNREPAIRABLE", "", "   "])
def test_sql_repairer_preserves_repairable_code_when_model_gives_no_sql(
    model_output: str,
) -> None:
    llm = StubLLMAdapter(responses=[model_output])
    repairer = SQLRepairer(llm)
    ctx = _make_context_with_error(
        question="统计订单汇总",
        failed_sql="SELECT SUM(order_amount) FROM orders;",
        error_code=ErrorCode.UNKNOWN_COLUMN,
        error_message="未知字段 order_amount",
    )

    res = repairer.run(ctx)
    assert res.status == StageStatus.FAILED
    assert res.error is not None
    # Keep the original repairable code so the orchestrator can count/limit further attempts.
    assert res.error.code == ErrorCode.UNKNOWN_COLUMN
    assert res.error.stage == StageName.SQL_REPAIRER.value
    assert ctx.validated_sql == "SHOULD_BE_CLEARED"


def test_sql_repairer_records_unprocessed_raw_output_on_success_and_decline() -> None:
    """Repairer raw_output must survive both a usable SQL reply and a model refusal."""
    raw_success = "修复如下：\n```sql\nSELECT SUM(total_amount) FROM orders;\n```"
    repairer = SQLRepairer(StubLLMAdapter(responses=[raw_success]))
    ctx = _make_context_with_error(
        question="统计订单金额",
        failed_sql="SELECT SUM(order_amount) FROM orders;",
        error_code=ErrorCode.UNKNOWN_COLUMN,
        error_message="未知字段 order_amount",
    )
    res = repairer.run(ctx)
    assert res.status == StageStatus.SUCCESS
    assert res.metadata["raw_output"] == raw_success
    assert res.metadata["provider"] == "stub"
    assert res.metadata["model"] == "stub-llm-v1"
    assert res.metadata["attempt"] == 1

    refused = SQLRepairer(StubLLMAdapter(responses=["UNREPAIRABLE"])).run(
        _make_context_with_error(
            question="统计订单金额",
            failed_sql="SELECT SUM(order_amount) FROM orders;",
            error_code=ErrorCode.UNKNOWN_COLUMN,
            error_message="未知字段 order_amount",
        )
    )
    assert refused.status == StageStatus.FAILED
    assert refused.metadata["raw_output"] == "UNREPAIRABLE"
    assert refused.metadata["attempt"] == 1
