import { useCallback, useEffect, useRef, useState } from "react";
import { clearHistory, fetchHistory } from "../api/client";
import type { HistoryListItem } from "../types/api";

/** `loading` 首屏加载中；`ready` 服务端可用；`offline` 后端不可达，调用方应降级到内存历史。 */
export type HistoryFeedStatus = "loading" | "ready" | "offline";

export interface HistoryFeed {
  status: HistoryFeedStatus;
  /** 服务端是否启用了历史持久化（`HISTORY_ENABLED=false` 时为 false）。 */
  enabled: boolean;
  items: HistoryListItem[];
  refresh: () => void;
  clear: () => Promise<void>;
}

/**
 * 服务端查询历史列表（C30）。
 *
 * 只负责「拉列表 / 清空」，详情由调用方按需 `fetchHistoryDetail`，因为回看一份快照
 * 才需要传响应体，列表不应该背着 20 份完整结果。
 */
export function useHistoryFeed(limit = 20): HistoryFeed {
  const [status, setStatus] = useState<HistoryFeedStatus>("loading");
  const [enabled, setEnabled] = useState(false);
  const [items, setItems] = useState<HistoryListItem[]>([]);
  const seqRef = useRef(0);

  const refresh = useCallback(() => {
    const seq = seqRef.current + 1;
    seqRef.current = seq;

    void fetchHistory(limit)
      .then((payload) => {
        if (seq !== seqRef.current) return;
        setEnabled(payload.enabled);
        setItems(payload.items);
        setStatus("ready");
      })
      .catch(() => {
        if (seq !== seqRef.current) return;
        setEnabled(false);
        setItems([]);
        setStatus("offline");
      });
  }, [limit]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const clear = useCallback(async () => {
    try {
      await clearHistory();
      setItems([]);
    } catch {
      /* 后端不可达时保留列表，由页面提示降级，不抛错打断交互 */
    }
  }, []);

  return { status, enabled, items, refresh, clear };
}
