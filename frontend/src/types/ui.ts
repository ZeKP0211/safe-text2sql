/**
 * 前端视图态类型：与 `types/api.ts` 的后端契约类型分开维护。
 */

import type { HealthResponse, MockScenarioName } from "./api";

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
