import { useCallback, useEffect, useRef, useState } from "react";
import { executeQuery } from "../api/client";
import type { PipelineStatus, QueryRequest, QueryResponse } from "../types/api";
import type { RequestFailure } from "../types/ui";

const REQUEST_TIMEOUT_MS = 60_000;
const NETWORK_FAILURE_MESSAGE = "请求失败（网络或服务异常）";
const TIMEOUT_MESSAGE = "查询超时";

/** 一次查询的结局，用于写入会话级历史。 */
export interface RunOutcome {
  status: PipelineStatus | "request_failed";
}

export interface QueryRunner {
  loading: boolean;
  response: QueryResponse | null;
  failure: RequestFailure | null;
  /**
   * 每次发起查询自增，供结果区当 `key` 用。
   *
   * 不能用 `trace_id`：Mock 管道的 trace_id 是固定常量，切换查询时组件不会重建，
   * 表格/图表的选择状态会残留到下一次结果上。
   */
  runId: number;
  /** 已有请求在途时返回 null，避免重复提交。 */
  run: (payload: QueryRequest) => Promise<RunOutcome | null>;
}

/**
 * 查询提交与结果状态。
 *
 * - 查询进行中时忽略重复提交；
 * - 请求序号用于丢弃过期响应；
 * - 60 秒未返回则中止请求并给出可重试的失败态，避免无限 loading；
 * - 业务失败（blocked / failed）走 `response`，只有传输层失败才进 `failure`。
 */
export function useQueryRunner(): QueryRunner {
  const [loading, setLoading] = useState(false);
  const [response, setResponse] = useState<QueryResponse | null>(null);
  const [failure, setFailure] = useState<RequestFailure | null>(null);
  const [runId, setRunId] = useState(0);
  const requestSeq = useRef(0);
  const loadingRef = useRef(false);
  const controllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      requestSeq.current += 1;
      controllerRef.current?.abort();
    };
  }, []);

  const run = useCallback(async (payload: QueryRequest): Promise<RunOutcome | null> => {
    if (loadingRef.current) return null;
    loadingRef.current = true;

    const seq = requestSeq.current + 1;
    requestSeq.current = seq;

    setLoading(true);
    setFailure(null);
    setResponse(null);
    setRunId(seq);

    const controller = new AbortController();
    controllerRef.current = controller;
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

    try {
      const res = await executeQuery(payload, { signal: controller.signal });
      if (seq !== requestSeq.current) return null;
      setResponse(res);
      return { status: res.status };
    } catch (err: unknown) {
      if (seq !== requestSeq.current) return null;
      const aborted = err instanceof Error && err.name === "AbortError";
      setFailure(
        aborted
          ? {
              message: TIMEOUT_MESSAGE,
              detail: `超过 ${REQUEST_TIMEOUT_MS / 1000} 秒未收到响应，请重试或换一个问题。`,
            }
          : {
              message: NETWORK_FAILURE_MESSAGE,
              detail: err instanceof Error ? err.message : String(err),
            }
      );
      return { status: "request_failed" };
    } finally {
      window.clearTimeout(timer);
      controllerRef.current = null;
      loadingRef.current = false;
      if (seq === requestSeq.current) setLoading(false);
    }
  }, []);

  return { loading, response, failure, runId, run };
}
