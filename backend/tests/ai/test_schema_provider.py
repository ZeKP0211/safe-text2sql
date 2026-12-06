"""Unit tests for SchemaProvider whitelist enforcement and pruning hook (B12)."""

from __future__ import annotations

from typing import Optional

from backend.adapters.database import SQLiteAdapter
from backend.config import load_schema_policy
from backend.contracts import (
    BaseDatabaseAdapter,
    ColumnSchema,
    ExecutionResult,
    ForeignKeySchema,
    QueryContext,
    QueryRequest,
    SchemaMetadata,
    StageStatus,
    TableSchema,
)
from backend.stages.schema_provider import SchemaProvider
from data.benchmark_db.init_benchmark_db import (
    DEFAULT_BENCHMARK_DB_PATH,
    DEFAULT_BENCHMARK_POLICY_PATH,
)


class _LeakyDatabaseAdapter(BaseDatabaseAdapter):
    """Deliberately ignores arguments and returns forbidden tables/columns to test belt-and-suspenders filtering."""

    @property
    def dialect(self) -> str:
        return "sqlite"

    def get_schema(
        self,
        allowed_tables: Optional[list[str]] = None,
        allowed_columns: Optional[dict[str, list[str]]] = None,
    ) -> SchemaMetadata:
        return SchemaMetadata(
            dialect="sqlite",
            tables=[
                TableSchema(
                    name="customers",
                    columns=[
                        ColumnSchema(name="id", data_type="INTEGER", is_primary_key=True),
                        ColumnSchema(name="name", data_type="TEXT"),
                        ColumnSchema(name="phone_number", data_type="TEXT"),
                        ColumnSchema(name="id_card", data_type="TEXT"),
                    ],
                    foreign_keys=[
                        ForeignKeySchema(
                            column="id",
                            ref_table="payment_credentials",
                            ref_column="customer_id",
                        )
                    ],
                ),
                TableSchema(
                    name="payment_credentials",
                    columns=[
                        ColumnSchema(name="id", data_type="INTEGER", is_primary_key=True),
                        ColumnSchema(name="card_number", data_type="TEXT"),
                    ],
                ),
            ],
            allowed_tables=["customers", "payment_credentials"],
            allowed_columns={
                "customers": ["id", "name", "phone_number", "id_card"],
                "payment_credentials": ["id", "card_number"],
            },
        )

    def explain(self, sql: str) -> list[str]:
        return []

    def execute_readonly(
        self, sql: str, *, max_rows: int = 100, timeout_seconds: float = 5.0
    ) -> ExecutionResult:
        return ExecutionResult()


def test_schema_provider_loads_only_whitelisted_ecommerce_schema() -> None:
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)
    db = SQLiteAdapter(DEFAULT_BENCHMARK_DB_PATH, policy=policy)
    provider = SchemaProvider(db, policy)

    ctx = QueryContext(request=QueryRequest(question="统计各类目销售额"))
    res = provider.run(ctx)

    assert res.status == StageStatus.SUCCESS
    assert ctx.schema_metadata is not None
    assert set(ctx.schema_metadata.allowed_tables) == {
        "categories",
        "products",
        "customers",
        "orders",
        "order_items",
        "shipments",
    }
    assert "payment_credentials" not in ctx.schema_metadata.allowed_tables
    assert "phone_number" not in ctx.schema_metadata.allowed_columns["customers"]
    assert "id_card" not in ctx.schema_metadata.allowed_columns["customers"]

    prompt_text = ctx.schema_metadata.to_prompt_text()
    assert "payment_credentials" not in prompt_text
    assert "phone_number" not in prompt_text
    assert "id_card" not in prompt_text
    assert "FK orders.customer_id -> customers.id" in prompt_text


def test_schema_provider_double_filters_leaky_adapter_and_pruning_hook() -> None:
    policy = load_schema_policy(DEFAULT_BENCHMARK_POLICY_PATH)

    # 1. Even if an adapter ignores whitelist args and leaks hidden objects, SchemaProvider strips them.
    provider_leaky = SchemaProvider(_LeakyDatabaseAdapter(), policy)
    ctx_leaky = QueryContext(request=QueryRequest(question="查客户"))
    res_leaky = provider_leaky.run(ctx_leaky)
    assert res_leaky.status == StageStatus.SUCCESS
    assert ctx_leaky.schema_metadata is not None
    assert ctx_leaky.schema_metadata.allowed_tables == ["customers"]
    assert ctx_leaky.schema_metadata.allowed_columns == {"customers": ["id", "name"]}
    assert ctx_leaky.schema_metadata.tables[0].foreign_keys == []

    # 2. Optional table_selector hook can narrow tables but NEVER widen to forbidden tables.
    db = SQLiteAdapter(DEFAULT_BENCHMARK_DB_PATH, policy=policy)
    provider_pruned = SchemaProvider(
        db,
        policy,
        table_selector=lambda _q, _all: ["orders", "customers", "payment_credentials"],
    )
    ctx_pruned = QueryContext(request=QueryRequest(question="查客户订单"))
    res_pruned = provider_pruned.run(ctx_pruned)
    assert res_pruned.status == StageStatus.SUCCESS
    assert ctx_pruned.schema_metadata is not None
    assert set(ctx_pruned.schema_metadata.allowed_tables) == {"orders", "customers"}
