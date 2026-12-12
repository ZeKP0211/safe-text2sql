import type {
  HealthResponse,
  HistoryDetail,
  HistoryListResponse,
  MockScenariosResponse,
  QueryRequest,
  QueryResponse,
  UnfilteredSqlPreview,
} from "../types/api";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`HTTP ${response.status}: ${detail || response.statusText}`);
  }
  return (await response.json()) as T;
}

/** 无响应体的请求（当前只有历史清空的 204）。 */
async function requestVoid(path: string, init?: RequestInit): Promise<void> {
  const response = await fetch(`${API_BASE_URL}${path}`, init);
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`HTTP ${response.status}: ${detail || response.statusText}`);
  }
}

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/health");
}

export function fetchMockScenarios(): Promise<MockScenariosResponse> {
  return requestJson<MockScenariosResponse>("/api/mock-scenarios");
}

export function executeQuery(
  payload: QueryRequest,
  init?: RequestInit
): Promise<QueryResponse> {
  return requestJson<QueryResponse>("/api/query", {
    method: "POST",
    body: JSON.stringify(payload),
    ...init,
  });
}

/** C30：拉取持久化历史列表（摘要）；`offset` 用于「加载更多」。 */
export function fetchHistory(limit = 20, offset = 0): Promise<HistoryListResponse> {
  return requestJson<HistoryListResponse>(`/api/history?limit=${limit}&offset=${offset}`);
}

/** C30：按 id 取完整快照，用于回看而不重新执行。 */
export function fetchHistoryDetail(recordId: string): Promise<HistoryDetail> {
  return requestJson<HistoryDetail>(`/api/history/${encodeURIComponent(recordId)}`);
}

/** C30：清空服务端历史。 */
export function clearHistory(): Promise<void> {
  return requestVoid("/api/history", { method: "DELETE" });
}

/** 对照演示：获取未经安全过滤拦截的原始生成 SQL（后端严格不执行）。 */
export function fetchUnfilteredPreview(
  payload: QueryRequest,
  init?: RequestInit
): Promise<UnfilteredSqlPreview> {
  return requestJson<UnfilteredSqlPreview>("/api/compare/unfiltered-sql", {
    method: "POST",
    body: JSON.stringify(payload),
    ...init,
  });
}
