import type { RepairRecord, StageName, StageStatus, TraceEvent } from "../types/api";

/**
 * `trace[]` 的读取与展示策略。
 *
 * 所有「元数据长什么样」的判断都收在这里：组件只负责渲染，不再各自做类型守卫。
 */

/** 阶段短名：阶段条上的一行标签。 */
export const STAGE_SHORT: Record<StageName, string> = {
  schema_provider: "Schema",
  sql_generator: "生成",
  sql_validator: "校验",
  query_executor: "执行",
  sql_repairer: "修复",
  result_presenter: "呈现",
};

/** 阶段全名：详情头与跳转提示用。 */
export const STAGE_LABELS: Record<StageName, string> = {
  schema_provider: "Schema 加载",
  sql_generator: "SQL 生成",
  sql_validator: "SQL 校验",
  query_executor: "查询执行",
  sql_repairer: "SQL 修复",
  result_presenter: "结果呈现",
};

export const STATUS_LABELS: Record<StageStatus, string> = {
  success: "成功",
  failed: "失败",
  blocked: "拦截",
  skipped: "跳过",
};

/** 生成与修复阶段会调用模型，其余阶段不调用。 */
const MODEL_STAGES: ReadonlySet<StageName> = new Set<StageName>([
  "sql_generator",
  "sql_repairer",
]);

/** 从 `trace[].metadata` 读出的模型侧信息，全部做存在性守卫。 */
export interface LlmMeta {
  provider?: string;
  model?: string;
  tokens?: number;
  latencyMs?: number;
  promptVersion?: string;
  /** 模型原文；`hasRawOutput` 为 false 时无意义。空字符串是合法值（模型返回了空内容）。 */
  rawOutput?: string;
  /** `metadata.raw_output` 是否存在且为字符串——用于区分「没采集」与「采集到空」。 */
  hasRawOutput: boolean;
}

function asString(value: unknown): string | undefined {
  return typeof value === "string" && value.trim().length > 0 ? value : undefined;
}

function asNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

/** 阶段条的唯一键：`step_index` 与 `attempt` 共同决定一次「尝试」。 */
export function traceKey(event: TraceEvent): string {
  return `${event.step_index}-${event.attempt}`;
}

export function readLlmMeta(event: TraceEvent): LlmMeta {
  const meta = event.metadata ?? {};
  const raw = meta.raw_output;
  const hasRawOutput = typeof raw === "string";
  return {
    provider: asString(meta.provider),
    model: asString(meta.model),
    tokens: asNumber(meta.total_tokens),
    latencyMs: asNumber(meta.latency_ms),
    promptVersion: asString(meta.prompt_version),
    rawOutput: hasRawOutput ? raw : undefined,
    hasRawOutput,
  };
}

/** 该阶段是否本该有模型返回；没有 `raw_output` 时据此区分「未采集」与「不调模型」。 */
export function expectsModelCall(stage: StageName): boolean {
  return MODEL_STAGES.has(stage);
}

export function sortEvents(events: TraceEvent[]): TraceEvent[] {
  return [...events].sort((left, right) => left.step_index - right.step_index);
}

/** 默认展开：若最终经修复成功则优先展开修复节点（展示前后 SQL 对照），否则优先展开最终异常节点。 */
export function pickDefaultOpenKey(
  events: TraceEvent[],
  repairs: RepairRecord[]
): string | null {
  const sorted = sortEvents(events);
  const last = sorted[sorted.length - 1];
  const recoveredByRepair = repairs.length > 0 && last?.status === "success";

  if (recoveredByRepair) {
    const repairEvent = [...sorted].reverse().find((event) => event.stage === "sql_repairer");
    if (repairEvent) return traceKey(repairEvent);
  }

  const abnormal = [...sorted]
    .reverse()
    .find((event) => event.status === "failed" || event.status === "blocked");
  if (abnormal) return traceKey(abnormal);

  if (repairs.length > 0) {
    const repairEvent = sorted.find((event) => event.stage === "sql_repairer");
    if (repairEvent) return traceKey(repairEvent);
  }

  return null;
}

/** 顶部跳转入口：告诉用户「管道里最值得看的是哪一步」。 */
export function pickJumpTarget(
  events: TraceEvent[]
): { key: string; label: string } | null {
  const sorted = sortEvents(events);
  const last = sorted[sorted.length - 1];
  const repairEvent = [...sorted].reverse().find((event) => event.stage === "sql_repairer");

  if (last?.status === "success" && repairEvent) {
    return { key: traceKey(repairEvent), label: "查看修复过程" };
  }

  const abnormal = [...sorted]
    .reverse()
    .find((event) => event.status === "failed" || event.status === "blocked");
  if (abnormal) {
    const stageLabel = STAGE_LABELS[abnormal.stage] ?? abnormal.stage;
    return {
      key: traceKey(abnormal),
      label: abnormal.status === "blocked" ? `拦截于${stageLabel}` : `失败于${stageLabel}`,
    };
  }

  if (repairEvent) {
    return { key: traceKey(repairEvent), label: "查看修复过程" };
  }

  return null;
}

/** 按 `attempt` 关联 `repair_history`；对不上返回 null，由调用方跳过该块。 */
export function repairForAttempt(
  repairs: RepairRecord[],
  attempt: number
): RepairRecord | null {
  if (repairs.length === 0) return null;
  const matched = repairs.find((record) => record.attempt === attempt);
  if (matched) return matched;
  const byIndex = repairs[attempt - 1];
  return byIndex ?? null;
}
