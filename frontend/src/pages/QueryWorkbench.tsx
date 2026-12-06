import { useMemo, useState } from "react";
import { Button, Card, Space } from "antd";
import { HistoryList } from "../components/HistoryList";
import { QueryComposer } from "../components/QueryComposer";
import { ResultSection } from "../components/ResultSection";
import { useQueryHistory } from "../hooks/useQueryHistory";
import { useQueryRunner } from "../hooks/useQueryRunner";
import { FALLBACK_EXAMPLES, SCENARIO_LABELS } from "../lib/exampleQuestions";
import type { ExampleItem } from "../lib/exampleQuestions";
import type { MockScenarioName, QueryRequest } from "../types/api";
import type { QueryHistoryEntry } from "../types/ui";

interface QueryWorkbenchProps {
  scenarios: Record<MockScenarioName, string> | null;
}

/** 查询工作台：组合输入区、结果区与会话级历史。 */
export function QueryWorkbench({ scenarios }: QueryWorkbenchProps) {
  const [question, setQuestion] = useState("");
  const [selectedScenario, setSelectedScenario] = useState<MockScenarioName | null>(null);
  const [lastPayload, setLastPayload] = useState<QueryRequest | null>(null);
  const { loading, response, failure, run } = useQueryRunner();
  const { entries, record, clear } = useQueryHistory();

  const examples = useMemo<ExampleItem[]>(() => {
    if (!scenarios) return FALLBACK_EXAMPLES;
    return (Object.entries(scenarios) as Array<[MockScenarioName, string]>).map(([key, prompt]) => ({
      key,
      label: SCENARIO_LABELS[key],
      question: prompt,
      scenario: key,
    }));
  }, [scenarios]);

  const execute = async (payload: QueryRequest) => {
    setLastPayload(payload);
    const outcome = await run(payload);
    if (outcome) {
      record({
        question: payload.question,
        scenario: payload.mock_scenario ?? null,
        status: outcome.status,
      });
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

  const handleHistorySelect = (entry: QueryHistoryEntry) => {
    setQuestion(entry.question);
    setSelectedScenario(entry.scenario);
  };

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
        loading={loading}
        response={response}
        failure={failure}
        onRetry={canRetry && lastPayload !== null ? handleRetry : undefined}
      />

      <Card
        title="查询历史"
        extra={
          <Button size="small" onClick={clear} disabled={entries.length === 0}>
            清空
          </Button>
        }
      >
        <HistoryList entries={entries} onSelect={handleHistorySelect} />
      </Card>
    </Space>
  );
}
