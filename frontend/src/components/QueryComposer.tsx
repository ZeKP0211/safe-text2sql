import { Button, Input, Space, Tooltip, Typography } from "antd";
import type { ExampleItem } from "../lib/exampleQuestions";
import type { MockScenarioName } from "../types/api";

interface QueryComposerProps {
  question: string;
  selectedScenario: MockScenarioName | null;
  examples: ExampleItem[];
  loading: boolean;
  onQuestionChange: (value: string) => void;
  onExampleSelect: (item: ExampleItem) => void;
  onSubmit: () => void;
}

/** 问题输入区：示例问题填充、问题文本框、提交按钮。 */
export function QueryComposer({
  question,
  selectedScenario,
  examples,
  loading,
  onQuestionChange,
  onExampleSelect,
  onSubmit,
}: QueryComposerProps) {
  const canSubmit = !loading && question.trim().length > 0;

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Space wrap size={[8, 8]}>
        <Typography.Text type="secondary">示例问题：</Typography.Text>
        {examples.map((item) => (
          <Tooltip key={item.key} title={item.question}>
            <Button
              size="small"
              type={item.scenario !== null && selectedScenario === item.scenario ? "primary" : "default"}
              onClick={() => onExampleSelect(item)}
            >
              {item.label}
            </Button>
          </Tooltip>
        ))}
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
