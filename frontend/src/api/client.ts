import type {
  HealthResponse,
  MockScenariosResponse,
  QueryRequest,
  QueryResponse,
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
