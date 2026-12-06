import { useCallback, useRef, useState } from "react";
import { executeQuery } from "../api/client";
import type { QueryRequest, QueryResponse } from "../types/api";
import type { RequestFailure } from "../types/ui";

export interface QueryRunner {
  loading: boolean;
  response: QueryResponse | null;
  failure: RequestFailure | null;
  run: (payload: QueryRequest) => Promise<void>;
}

const REQUEST_FAILURE_MESSAGE = "请求失败（网络或服务异常）";

/**
 * 查询提交与结果状态。
 *
 * - 查询进行中时忽略重复提交，避免并发请求覆盖结果；
 * - 请求序号用于丢弃过期响应；
 * - 业务失败（blocked / failed）走 `response`，只有传输层失败才进 `failure`。
 */
export function useQueryRunner(): QueryRunner {
  const [loading, setLoading] = useState(false);
  const [response, setResponse] = useState<QueryResponse | null>(null);
  const [failure, setFailure] = useState<RequestFailure | null>(null);
  const requestSeq = useRef(0);
  const loadingRef = useRef(false);

  const run = useCallback(async (payload: QueryRequest) => {
    if (loadingRef.current) return;
    loadingRef.current = true;

    const seq = requestSeq.current + 1;
    requestSeq.current = seq;

    setLoading(true);
    setFailure(null);
    setResponse(null);

    try {
      const res = await executeQuery(payload);
      if (seq === requestSeq.current) setResponse(res);
    } catch (err: unknown) {
      if (seq === requestSeq.current) {
        setFailure({
          message: REQUEST_FAILURE_MESSAGE,
          detail: err instanceof Error ? err.message : String(err),
        });
      }
    } finally {
      loadingRef.current = false;
      if (seq === requestSeq.current) setLoading(false);
    }
  }, []);

  return { loading, response, failure, run };
}
