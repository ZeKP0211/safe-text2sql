/**
 * Phase 0 frozen TypeScript API contracts aligned with `docs/api_mock.json`
 * and `backend/contracts/models.py` / `backend/contracts/errors.py`.
 */

export type StageName =
  | "schema_provider"
  | "sql_generator"
  | "sql_validator"
  | "query_executor"
  | "sql_repairer"
  | "result_presenter";

export type StageStatus = "success" | "failed" | "blocked" | "skipped";

export type PipelineStatus = "success" | "blocked" | "failed";

export type ChartType = "table" | "bar" | "line" | "pie";

export type ErrorCategory =
  | "repairable"
  | "security_violation"
  | "execution_limit"
  | "system_error";

export type ErrorCode =
  | "SQL_SYNTAX_ERROR"
  | "UNKNOWN_COLUMN"
  | "UNKNOWN_TABLE"
  | "DIALECT_INCOMPATIBLE"
  | "RUNTIME_QUERY_ERROR"
  | "NON_SELECT_STATEMENT"
  | "MULTI_STATEMENT_INJECTION"
  | "FORBIDDEN_TABLE_ACCESS"
  | "FORBIDDEN_COLUMN_ACCESS"
  | "SYSTEM_CATALOG_ACCESS"
  | "DANGEROUS_SQL_SYNTAX"
  | "AUTHORIZER_DENIED"
  | "QUERY_TIMEOUT"
  | "MAX_REPAIR_EXCEEDED"
  | "LLM_ERROR"
  | "DATABASE_ERROR"
  | "VALIDATION_ERROR"
  | "INTERNAL_ERROR";

export type ModelTier = "default" | "weak" | "strong" | "auto";

export type MockScenarioName =
  | "normal_query"
  | "chart_query"
  | "security_blocked"
  | "repaired_success";

export interface StructuredError {
  code: ErrorCode;
  message: string;
  stage: string;
  details: Record<string, unknown>;
  category: ErrorCategory;
  is_repairable: boolean;
}

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface RiskWarning {
  code: string;
  severity: "low" | "medium" | "high";
  message: string;
  detail?: string | null;
}

export interface ChartConfig {
  chart_type: ChartType;
  title: string;
  echarts_option?: Record<string, unknown> | null;
  reason: string;
}

export interface PresentationResult {
  columns: string[];
  column_types: Record<string, string>;
  rows: Array<Record<string, unknown>>;
  row_count: number;
  truncated: boolean;
  recommended_chart: ChartType;
  chart_config?: ChartConfig | null;
}

export interface RepairRecord {
  attempt: number;
  failed_sql: string;
  error_code: ErrorCode;
  error_message: string;
  repaired_sql: string;
}

export interface TraceEvent {
  trace_id: string;
  step_index: number;
  stage: StageName;
  status: StageStatus;
  attempt: number;
  started_at: string;
  duration_ms: number;
  input_summary: string;
  output_summary: string;
  error?: StructuredError | null;
  metadata: Record<string, unknown>;
}

export interface QueryRequest {
  question: string;
  dialect?: string;
  max_rows?: number;
  preferred_chart?: ChartType | null;
  model_tier?: ModelTier;
  mock_scenario?: MockScenarioName | null;
}

export interface QueryResponse {
  trace_id: string;
  status: PipelineStatus;
  question: string;
  dialect: string;
  sql?: string | null;
  data?: PresentationResult | null;
  error?: StructuredError | null;
  risk_warnings: RiskWarning[];
  repair_count: number;
  repair_history: RepairRecord[];
  total_duration_ms: number;
  token_usage: TokenUsage;
  trace: TraceEvent[];
  /** `模型路由=自动` 时实际采用的档位与原因；手动选择时为 null。 */
  routed_tier?: "weak" | "strong" | null;
  route_reason?: string | null;
}

export interface HealthResponse {
  status: string;
  use_mock_pipeline: boolean;
  db_provider: string;
  llm_provider: string;
  /** C30：历史持久化是否启用（旧后端可能不返回）。 */
  history_enabled?: boolean;
}

/** C30：历史列表条目，只有摘要，不含响应体。 */
export interface HistoryListItem {
  id: string;
  trace_id: string;
  created_at: string;
  question: string;
  status: PipelineStatus;
  duration_ms: number;
  repair_count: number;
  row_count: number | null;
  error_code: string | null;
}

export interface HistoryListResponse {
  enabled: boolean;
  items: HistoryListItem[];
  has_more: boolean;
}

/** C30：完整历史记录，`response` 用于直接回看而不重新执行。 */
export interface HistoryDetail {
  item: HistoryListItem;
  request: QueryRequest;
  response: QueryResponse;
}

export interface MockScenariosResponse {
  use_mock_pipeline: boolean;
  scenarios: Record<MockScenarioName, string>;
}

/** 对照演示：无防护模式下模型直接生成的原始 SQL 预览（严格不执行）。 */
export interface UnfilteredSqlPreview {
  question: string;
  dialect: string;
  raw_sql: string;
  raw_output: string;
  executed: boolean;
  risk_level: "danger" | "warning" | "safe";
  would_block_code?: string | null;
  risk_summary: string;
  duration_ms: number;
  model: string;
}
