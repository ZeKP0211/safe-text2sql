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

/** 后端元信息 + 探测状态：`refresh` 供顶栏「重试连接」使用。 */
export interface BackendMetaState extends BackendMeta {
  /** 是否仍在探测（首次加载或用户重试后）。 */
  checking: boolean;
  refresh: () => void;
}

/** 页面运行模式：决定示例问题给的是「普通问题」还是「Mock 场景」。 */
export type QueryMode = "mock" | "real" | "offline";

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

/**
 * 历史列表行：把服务端摘要与本地会话记录统一成一种视图模型。
 *
 * `source` 决定「能否回看」与卡片头的来源标识；服务端条目带完整快照，本地条目只有
 * 问题与结局。`rowCount` / `durationMs` / `repairCount` / `errorCode` 只有服务端摘要
 * 才有，内存记录一律为 null（界面按占位符处理，不伪造数据）。
 */
export interface HistoryRow {
  id: string;
  question: string;
  scenario: MockScenarioName | null;
  status: HistoryStatus;
  /** 完成时间，毫秒时间戳。 */
  at: number;
  source: "server" | "memory";
  canView: boolean;
  rowCount: number | null;
  durationMs: number | null;
  repairCount: number | null;
  errorCode: string | null;
}
