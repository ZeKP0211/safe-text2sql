import { useState } from "react";
import { Card, Space } from "antd";
import { QueryComposer } from "../components/QueryComposer";
import { ResultSection } from "../components/ResultSection";
import { useQueryRunner } from "../hooks/useQueryRunner";
import type { MockScenarioName } from "../types/api";

interface QueryWorkbenchProps {
  scenarios: Record<MockScenarioName, string> | null;
}

/** 查询工作台：组合输入区与结果区，持有问题与 Mock 场景选择。 */
export function QueryWorkbench({ scenarios }: QueryWorkbenchProps) {
  const [question, setQuestion] = useState("");
  const [selectedScenario, setSelectedScenario] = useState<MockScenarioName | null>(null);
  const { loading, response, failure, run } = useQueryRunner();

  const handleSubmit = () => {
    const trimmed = question.trim();
    if (!trimmed) return;
    void run({
      question: trimmed,
      dialect: "sqlite",
      max_rows: 100,
      mock_scenario: selectedScenario,
    });
  };

  const handleScenarioSelect = (scenario: MockScenarioName, prompt: string) => {
    setSelectedScenario(scenario);
    setQuestion(prompt);
  };

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Card title="查询">
        <QueryComposer
          question={question}
          selectedScenario={selectedScenario}
          scenarios={scenarios}
          loading={loading}
          onQuestionChange={(value) => {
            setQuestion(value);
            setSelectedScenario(null);
          }}
          onScenarioSelect={handleScenarioSelect}
          onSubmit={handleSubmit}
        />
      </Card>

      <ResultSection loading={loading} response={response} failure={failure} />
    </Space>
  );
}
