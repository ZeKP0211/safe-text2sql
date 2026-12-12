"""Runtime configuration and declarative schema policy loader."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field

ThinkingEffort = Literal["minimal", "low", "medium", "high"]
VALID_THINKING_EFFORTS: frozenset[str] = frozenset({"minimal", "low", "medium", "high"})

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY_PATH = Path(__file__).resolve().parent / "schema_policy.yaml"
DEFAULT_DEV_FIXTURE_DB = PROJECT_ROOT / "data" / "dev_fixture.db"
# Query history lives in a runtime-only SQLite file: `data/runtime/` is gitignored so
# accumulated snapshots (which include result rows) never enter version control.
DEFAULT_HISTORY_DB = PROJECT_ROOT / "data" / "runtime" / "history.db"
DEFAULT_ROUTER_MODEL_PATH = Path(__file__).resolve().parent / "router_model.json"


class SafetyLimits(BaseModel):
    """Hard execution and feedback bounds."""

    max_rows: int = Field(default=100, ge=1, le=1000)
    query_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    max_repair_attempts: int = Field(default=2, ge=0, le=5)


class SchemaPolicy(BaseModel):
    """Declarative whitelist/blacklist policy decoupling Track A security from Track B schema."""

    dialect: str = "sqlite"
    database_name: str = "dev_fixture"
    allowed_tables: list[str] = Field(default_factory=list)
    allowed_columns: dict[str, list[str]] = Field(default_factory=dict)
    forbidden_tables: list[str] = Field(default_factory=list)
    forbidden_columns: dict[str, list[str]] = Field(default_factory=dict)
    limits: SafetyLimits = Field(default_factory=SafetyLimits)

    def is_table_allowed(self, table_name: str) -> bool:
        normalized = table_name.strip().lower()
        forbidden = {t.lower() for t in self.forbidden_tables}
        if normalized in forbidden:
            return False
        return normalized in {t.lower() for t in self.allowed_tables}

    def is_column_allowed(self, table_name: str, column_name: str) -> bool:
        if not self.is_table_allowed(table_name):
            return False
        t_norm = table_name.strip().lower()
        c_norm = column_name.strip().lower()
        for tbl, cols in self.forbidden_columns.items():
            if tbl.lower() == t_norm and c_norm in {c.lower() for c in cols}:
                return False
        for tbl, cols in self.allowed_columns.items():
            if tbl.lower() == t_norm:
                return c_norm in {c.lower() for c in cols}
        return False


class AppSettings(BaseModel):
    """Application settings supporting zero-code adapter switching and Mock mode."""

    use_mock_pipeline: bool = True
    db_provider: str = "sqlite"
    db_path: str = str(DEFAULT_DEV_FIXTURE_DB)
    llm_provider: str = "openai"
    llm_model: str = "gpt-4o-mini"
    llm_enable_thinking: Optional[bool] = None
    llm_thinking_effort: Optional[ThinkingEffort] = None
    # Optional per-tier overrides used by QueryRequest.model_tier. Empty means "reuse
    # llm_model"; this keeps the default single-model deployment unchanged.
    weak_llm_model: str = ""
    strong_llm_model: str = ""
    strong_llm_enable_thinking: bool = True
    # Trained demo-domain weak_wrong router; missing/corrupt file falls back to the
    # deterministic coverage/shape guards.
    routing_model_path: str = str(DEFAULT_ROUTER_MODEL_PATH)
    schema_policy_path: str = str(DEFAULT_POLICY_PATH)
    max_repair_attempts: int = 2
    max_rows: int = 100
    query_timeout_seconds: float = 5.0
    # Defaults to False so explicitly constructed settings (tests, embedded use) never
    # touch the filesystem; `get_settings()` opts in with default=True for the app itself.
    history_enabled: bool = False
    history_db_path: str = str(DEFAULT_HISTORY_DB)
    history_max_records: int = Field(default=200, ge=1, le=10000)
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )


def _parse_bool(raw: Optional[str], default: bool) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_optional_bool(raw: Optional[str]) -> Optional[bool]:
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value '{raw}'. Expected true/false.")


def _parse_thinking_effort(raw: Optional[str]) -> Optional[ThinkingEffort]:
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip().lower()
    if normalized not in VALID_THINKING_EFFORTS:
        raise ValueError(
            f"Invalid LLM_THINKING_EFFORT '{raw}'. "
            f"Expected one of: {', '.join(sorted(VALID_THINKING_EFFORTS))}."
        )
    return normalized  # type: ignore[return-value]


def _parse_csv(raw: Optional[str], default: list[str]) -> list[str]:
    if raw is None or not raw.strip():
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def get_settings() -> AppSettings:
    """Load runtime settings from environment variables."""
    default_cors = ["http://localhost:5173", "http://127.0.0.1:5173"]
    return AppSettings(
        use_mock_pipeline=_parse_bool(os.getenv("USE_MOCK_PIPELINE"), default=True),
        db_provider=os.getenv("DB_PROVIDER", "sqlite"),
        db_path=os.getenv("DB_PATH", str(DEFAULT_DEV_FIXTURE_DB)),
        llm_provider=os.getenv("LLM_PROVIDER", "openai"),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        llm_enable_thinking=_parse_optional_bool(os.getenv("LLM_ENABLE_THINKING")),
        llm_thinking_effort=_parse_thinking_effort(os.getenv("LLM_THINKING_EFFORT")),
        weak_llm_model=os.getenv("WEAK_LLM_MODEL", ""),
        strong_llm_model=os.getenv("STRONG_LLM_MODEL", ""),
        strong_llm_enable_thinking=_parse_bool(
            os.getenv("STRONG_LLM_ENABLE_THINKING"), default=True
        ),
        routing_model_path=os.getenv("ROUTING_MODEL_PATH", str(DEFAULT_ROUTER_MODEL_PATH)),
        schema_policy_path=os.getenv("SCHEMA_POLICY_PATH", str(DEFAULT_POLICY_PATH)),
        max_repair_attempts=int(os.getenv("MAX_REPAIR_ATTEMPTS", "2")),
        max_rows=int(os.getenv("MAX_ROWS", "100")),
        query_timeout_seconds=float(os.getenv("QUERY_TIMEOUT_SECONDS", "5.0")),
        # Environment default is ON: a plain `uvicorn` run gets persistent history with
        # zero configuration. Explicit `AppSettings(...)` stays OFF (model default).
        history_enabled=_parse_bool(os.getenv("HISTORY_ENABLED"), default=True),
        history_db_path=os.getenv("HISTORY_DB_PATH", str(DEFAULT_HISTORY_DB)),
        history_max_records=int(os.getenv("HISTORY_MAX_RECORDS", "200")),
        cors_origins=_parse_csv(os.getenv("CORS_ORIGINS"), default=default_cors),
    )


def load_schema_policy(path: Optional[Path | str] = None) -> SchemaPolicy:
    """Load and validate a YAML schema policy file."""
    policy_path = Path(path) if path is not None else Path(get_settings().schema_policy_path)
    with policy_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return SchemaPolicy.model_validate(raw)
