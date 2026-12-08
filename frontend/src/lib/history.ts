import type { HistoryListItem } from "../types/api";
import type { HistoryRow, QueryHistoryEntry } from "../types/ui";

export type HistoryDraft = Omit<QueryHistoryEntry, "id" | "timestamp">;

/**
 * 把一条查询结果并入会话级历史：同问题同场景的旧记录合并并置顶，整体截断到 limit。
 */
export function mergeHistory(
  previous: QueryHistoryEntry[],
  draft: HistoryDraft,
  limit: number,
  id: string,
  timestamp: number
): QueryHistoryEntry[] {
  const deduped = previous.filter(
    (item) => !(item.question === draft.question && item.scenario === draft.scenario)
  );
  return [{ ...draft, id, timestamp }, ...deduped].slice(0, limit);
}

/**
 * 服务端历史摘要 → 列表行。
 *
 * 服务端条目一定带完整快照（连越权/失败的记录也存了当时的响应），所以可以回看；
 * 摘要里的行数、耗时、修复次数、错误码全部带过来，历史行才能一眼看出「当时发生了什么」。
 */
export function toHistoryRow(remote: HistoryListItem): HistoryRow {
  return {
    id: remote.id,
    question: remote.question,
    scenario: null,
    status: remote.status,
    at: Date.parse(remote.created_at),
    source: "server",
    canView: true,
    rowCount: remote.row_count,
    durationMs: remote.duration_ms,
    repairCount: remote.repair_count,
    errorCode: remote.error_code,
  };
}

/** 会话级记录 → 列表行：只有问题与结局，没有响应体，因此不能回看。 */
export function toHistoryRowFromMemory(entry: QueryHistoryEntry): HistoryRow {
  return {
    id: entry.id,
    question: entry.question,
    scenario: entry.scenario,
    status: entry.status,
    at: entry.timestamp,
    source: "memory",
    canView: false,
    rowCount: null,
    durationMs: null,
    repairCount: null,
    errorCode: null,
  };
}
