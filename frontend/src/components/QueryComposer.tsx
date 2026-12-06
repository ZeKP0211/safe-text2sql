import type { KeyboardEvent } from "react";
import { Button, Input, Tooltip, Typography } from "antd";
import { IconSearch } from "./icons";
import type { ExampleItem } from "../lib/exampleQuestions";
import type { MockScenarioName } from "../types/api";
import type { QueryMode } from "../types/ui";

interface QueryComposerProps {
  question: string;
  selectedScenario: MockScenarioName | null;
  examples: ExampleItem[];
  mode: QueryMode;
  loading: boolean;
  onQuestionChange: (value: string) => void;
  onExampleSelect: (item: ExampleItem) => void;
  onSubmit: () => void;
}

/**
 * 提问区：文本框 + 提交 + 示例。
 *
 * - `Ctrl / ⌘ + Enter` 提交，避免长问题必须去点按钮；
 * - Mock 模式下示例绑定固定场景（会随请求发送 `mock_scenario`），真实模式下只当普通例句，
 *   两种模式的文案分开，避免用户以为按钮是「安全开关」。
 */
export function QueryComposer({
  question,
  selectedScenario,
  examples,
  mode,
  loading,
  onQuestionChange,
  onExampleSelect,
  onSubmit,
}: QueryComposerProps) {
  const canSubmit = !loading && question.trim().length > 0;

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      if (canSubmit) onSubmit();
    }
  };

  return (
    <div>
      <Input.TextArea
        value={question}
        onChange={(event) => onQuestionChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="用一句话描述想查的数据，例如：列出研发部所有员工的姓名、职位和入职日期"
        autoSize={{ minRows: 4, maxRows: 8 }}
        maxLength={1000}
        autoFocus
      />

      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          marginTop: 12,
        }}
      >
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          Ctrl / ⌘ + Enter 提交
        </Typography.Text>
        <Button
          type="primary"
          icon={<IconSearch size={15} />}
          loading={loading}
          disabled={!canSubmit}
          onClick={onSubmit}
        >
          {loading ? "查询中" : "查询"}
        </Button>
      </div>

      {examples.length > 0 ? (
        <div style={{ marginTop: 18 }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {mode === "mock" ? "演示场景（对应固定 Mock 响应）" : "试试这些"}
          </Typography.Text>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 8 }}>
            {examples.map((item) => (
              <Tooltip key={item.key} title={item.question}>
                <Button
                  size="small"
                  type={item.scenario !== null && selectedScenario === item.scenario ? "primary" : "default"}
                  onClick={() => onExampleSelect(item)}
                  style={{ borderRadius: 999, paddingInline: 12 }}
                >
                  {item.label}
                </Button>
              </Tooltip>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
