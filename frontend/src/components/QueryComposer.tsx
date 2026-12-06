import { Button, Input, Space, Tooltip, Typography } from "antd";
import type { MockScenarioName } from "../types/api";

const SCENARIO_LABELS: Record<MockScenarioName, string> = {
  normal_query: "普通查询",
  chart_query: "图表查询",
  security_blocked: "安全拦截",
  repaired_success: "修复成功",
};

interface QueryComposerProps {
  question: string;
  selectedScenario: MockScenarioName | null;
  scenarios: Record<MockScenarioName, string> | null;
  loading: boolean;
  onQuestionChange: (value: string) => void;
  onScenarioSelect: (scenario: MockScenarioName, prompt: string) => void;
  onSubmit: () => void;
}

/** 问题输入区：示例问题填充、问题文本框、提交按钮。 */
export function QueryComposer({
  question,
  selectedScenario,
  scenarios,
  loading,
  onQuestionChange,
  onScenarioSelect,
  onSubmit,
}: QueryComposerProps) {
  const canSubmit = !loading && question.trim().length > 0;

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Space wrap size={[8, 8]}>
        <Typography.Text type="secondary">示例问题：</Typography.Text>
        {scenarios ? (
          (Object.entries(scenarios) as Array<[MockScenarioName, string]>).map(([key, prompt]) => (
            <Tooltip key={key} title={prompt}>
              <Button
                size="small"
                type={selectedScenario === key ? "primary" : "default"}
                onClick={() => onScenarioSelect(key, prompt)}
              >
                {SCENARIO_LABELS[key]}
              </Button>
            </Tooltip>
          ))
        ) : (
          <Typography.Text type="secondary">后端未连接，示例问题不可用</Typography.Text>
        )}
      </Space>

      <Input.TextArea
        value={question}
        onChange={(event) => onQuestionChange(event.target.value)}
        placeholder="用自然语言描述你想查询的数据，例如：列出研发部所有员工的姓名、职位和入职日期"
        autoSize={{ minRows: 3, maxRows: 6 }}
        maxLength={1000}
        showCount
      />

      <Button type="primary" loading={loading} disabled={!canSubmit} onClick={onSubmit}>
        {loading ? "查询中…" : "查询"}
      </Button>
    </Space>
  );
}
