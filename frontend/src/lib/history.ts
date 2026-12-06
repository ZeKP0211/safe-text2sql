import type { QueryHistoryEntry } from "../types/ui";

export type HistoryDraft = Omit<QueryHistoryEntry, "id" | "timestamp">;

/**
 * 把一条查询结果并入历史：同问题同场景的旧记录合并并置顶，整体截断到 limit。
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
