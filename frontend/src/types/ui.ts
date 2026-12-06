/**
 * 前端视图态类型：与 `types/api.ts` 的后端契约类型分开维护。
 */

import type { HealthResponse, MockScenarioName, PipelineStatus } from "./api";

/** fetch 抛错或收到非 2xx 时的请求失败视图态。 */
export interface RequestFailure {
  /** 面向用户的简短说明。 */
  message: string;
  /** 原始错误信息，便于排查，不做结构化假设。 */
  detail?: string;
}

/** 后端元信息：`/health` 与 `/api/mock-scenarios` 的聚合结果，离线时对应字段为 null。 */
export interface BackendMeta {
  health: HealthResponse | null;
  scenarios: Record<MockScenarioName, string> | null;
}

/** 查询历史的状态：业务状态之外的传输层失败。 */
export type HistoryStatus = PipelineStatus | "request_failed";

/** 会话级查询历史条目（不持久化）。 */
export interface QueryHistoryEntry {
  id: string;
  question: string;
  scenario: MockScenarioName | null;
  status: HistoryStatus;
  /** 完成时间，毫秒时间戳。 */
  timestamp: number;
}
