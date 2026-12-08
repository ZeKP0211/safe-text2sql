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
  /** 服务端还有更早的记录，可继续加载。 */
  hasMore: boolean;
  loadingMore: boolean;
  refresh: () => void;
  loadMore: () => void;
  /** 清空服务端历史；失败返回 false，由页面提示，不抛错打断交互。 */
  clear: () => Promise<boolean>;
}

/**
 * 服务端查询历史列表（C30）。
 *
 * 只负责「拉列表 / 翻页 / 清空」，详情由调用方按需 `fetchHistoryDetail`，因为回看一份
 * 快照才需要传响应体，列表不应该背着 20 份完整结果。
 */
export function useHistoryFeed(pageSize = 20): HistoryFeed {
  const [status, setStatus] = useState<HistoryFeedStatus>("loading");
  const [enabled, setEnabled] = useState(false);
  const [items, setItems] = useState<HistoryListItem[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const seqRef = useRef(0);
  const loadingMoreRef = useRef(false);

  const refresh = useCallback(() => {
    const seq = seqRef.current + 1;
    seqRef.current = seq;

    void fetchHistory(pageSize, 0)
      .then((payload) => {
        if (seq !== seqRef.current) return;
        setEnabled(payload.enabled);
        setItems(payload.items);
        setHasMore(payload.has_more);
        setStatus("ready");
      })
      .catch(() => {
        if (seq !== seqRef.current) return;
        setEnabled(false);
        setItems([]);
        setHasMore(false);
        setStatus("offline");
      });
  }, [pageSize]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const loadMore = useCallback(() => {
    if (loadingMoreRef.current || !hasMore) return;
    loadingMoreRef.current = true;
    setLoadingMore(true);

    const seq = seqRef.current;
    void fetchHistory(pageSize, items.length)
      .then((payload) => {
        if (seq !== seqRef.current) return;
        setEnabled(payload.enabled);
        setItems((previous) => [...previous, ...payload.items]);
        setHasMore(payload.has_more);
      })
      .catch(() => {
        /* 翻页失败不改动已有列表，只把「还有更多」关掉，避免反复点击 */
        if (seq === seqRef.current) setHasMore(false);
      })
      .finally(() => {
        loadingMoreRef.current = false;
        setLoadingMore(false);
      });
  }, [hasMore, items.length, pageSize]);

  const clear = useCallback(async () => {
    try {
      await clearHistory();
      setItems([]);
      setHasMore(false);
      return true;
    } catch {
      return false;
    }
  }, []);

  return { status, enabled, items, hasMore, loadingMore, refresh, loadMore, clear };
}
