import { useMemo, useState } from "react";
import { Button, Card, Space, Tag } from "antd";
import { fetchHistoryDetail } from "../api/client";
import { HistoryList } from "../components/HistoryList";
import { QueryComposer } from "../components/QueryComposer";
import { ResultSection } from "../components/ResultSection";
import { useHistoryFeed } from "../hooks/useHistoryFeed";
import { useQueryHistory } from "../hooks/useQueryHistory";
import { useQueryRunner } from "../hooks/useQueryRunner";
import { FALLBACK_EXAMPLES, SCENARIO_LABELS } from "../lib/exampleQuestions";
import { toHistoryRow, toHistoryRowFromMemory } from "../lib/history";
import type { ExampleItem } from "../lib/exampleQuestions";
import type { HistoryDetail, MockScenarioName, QueryRequest } from "../types/api";
import type { HistoryRow } from "../types/ui";

interface QueryWorkbenchProps {
  scenarios: Record<MockScenarioName, string> | null;
}

/** 结果区当前展示的是实时结果还是某条历史快照。 */
type ViewTarget = { kind: "live" } | { kind: "history"; detail: HistoryDetail };

/** 查询工作台：组合输入区、结果区与会话级/持久化历史。 */
export function QueryWorkbench({ scenarios }: QueryWorkbenchProps) {
  const [question, setQuestion] = useState("");
  const [selectedScenario, setSelectedScenario] = useState<MockScenarioName | null>(null);
  const [lastPayload, setLastPayload] = useState<QueryRequest | null>(null);
  const [viewing, setViewing] = useState<ViewTarget>({ kind: "live" });
  const { loading, response, failure, run } = useQueryRunner();
  const { entries, record, clear: clearMemory } = useQueryHistory();
  const feed = useHistoryFeed();

  const persisted = feed.status === "ready" && feed.enabled;

  const examples = useMemo<ExampleItem[]>(() => {
    if (!scenarios) return FALLBACK_EXAMPLES;
    return (Object.entries(scenarios) as Array<[MockScenarioName, string]>).map(([key, prompt]) => ({
      key,
      label: SCENARIO_LABELS[key],
      question: prompt,
      scenario: key,
    }));
  }, [scenarios]);

  const rows = useMemo<HistoryRow[]>(() => {
    if (persisted) return feed.items.map(toHistoryRow);
    return entries.map(toHistoryRowFromMemory);
  }, [persisted, feed.items, entries]);

  const execute = async (payload: QueryRequest) => {
    setLastPayload(payload);
    setViewing({ kind: "live" });
    const outcome = await run(payload);
    if (outcome) {
      record({
        question: payload.question,
        scenario: payload.mock_scenario ?? null,
        status: outcome.status,
      });
      feed.refresh();
    }
  };

  const handleSubmit = () => {
    const trimmed = question.trim();
    if (!trimmed) return;
    void execute({
      question: trimmed,
      dialect: "sqlite",
      max_rows: 100,
      mock_scenario: selectedScenario,
    });
  };

  const handleRetry = () => {
    if (lastPayload) void execute(lastPayload);
  };

  const handleExampleSelect = (item: ExampleItem) => {
    setQuestion(item.question);
    setSelectedScenario(item.scenario);
  };

  const handleView = (row: HistoryRow) => {
    if (!row.canView) return;
    void fetchHistoryDetail(row.id)
      .then((detail) => setViewing({ kind: "history", detail }))
      .catch(() => {
        /* 记录可能已被清空：刷新列表，保持静默 */
        feed.refresh();
      });
  };

  const handleRerun = (row: HistoryRow) => {
    if (row.source === "memory") {
      void execute({
        question: row.question,
        dialect: "sqlite",
        max_rows: 100,
        mock_scenario: row.scenario,
      });
      return;
    }
    void fetchHistoryDetail(row.id)
      .then((detail) => execute(detail.request))
      .catch(() => feed.refresh());
  };

  const handleClear = () => {
    setViewing({ kind: "live" });
    clearMemory();
    if (persisted) void feed.clear();
  };

  const historical = viewing.kind === "history" ? viewing.detail : null;
  const viewingId = historical ? historical.item.id : null;
  const canRetry = failure !== null || response?.status === "failed";

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Card title="查询">
        <QueryComposer
          question={question}
          selectedScenario={selectedScenario}
          examples={examples}
          loading={loading}
          onQuestionChange={(value) => {
            setQuestion(value);
            setSelectedScenario(null);
          }}
          onExampleSelect={handleExampleSelect}
          onSubmit={handleSubmit}
        />
      </Card>

      <ResultSection
        key={viewingId ?? "live"}
        loading={historical ? false : loading}
        response={historical ? historical.response : response}
        failure={historical ? null : failure}
        historical={historical ? { at: Date.parse(historical.item.created_at) } : undefined}
        onRetry={
          historical
            ? () => void execute(historical.request)
            : canRetry && lastPayload !== null
              ? handleRetry
              : undefined
        }
      />

      <Card
        title="查询历史"
        extra={
          <Space size={8}>
            <Tag color={persisted ? "blue" : "default"}>
              {persisted
                ? "已持久化"
                : feed.status === "loading"
                  ? "加载中…"
                  : "仅本次会话"}
            </Tag>
            <Button size="small" onClick={handleClear} disabled={rows.length === 0}>
              清空
            </Button>
          </Space>
        }
      >
        <HistoryList
          rows={rows}
          persisted={persisted}
          viewingId={viewingId}
          onView={handleView}
          onRerun={handleRerun}
        />
      </Card>
    </Space>
  );
}
