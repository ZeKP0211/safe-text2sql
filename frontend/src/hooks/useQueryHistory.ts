import { useCallback, useState } from "react";
import { mergeHistory } from "../lib/history";
import type { HistoryDraft } from "../lib/history";
import type { QueryHistoryEntry } from "../types/ui";

const DEFAULT_LIMIT = 10;

function createId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

/**
 * 会话级查询历史：仅保存在内存里，刷新即清空。
 *
 * 与最近一条同问题、同场景的记录合并，避免重试把历史刷满。
 */
export function useQueryHistory(limit = DEFAULT_LIMIT) {
  const [entries, setEntries] = useState<QueryHistoryEntry[]>([]);

  const record = useCallback(
    (draft: HistoryDraft) => {
      setEntries((previous) => mergeHistory(previous, draft, limit, createId(), Date.now()));
    },
    [limit]
  );

  const clear = useCallback(() => setEntries([]), []);

  return { entries, record, clear };
}
