import type { KeyboardEvent } from "react";
import { Button, Input, Segmented, Switch, Tooltip, Typography } from "antd";
import { IconSearch } from "./icons";
import type { ExampleItem } from "../lib/exampleQuestions";
import type { MockScenarioName, ModelTier } from "../types/api";
import type { QueryMode } from "../types/ui";

interface QueryComposerProps {
  question: string;
  selectedScenario: MockScenarioName | null;
  examples: ExampleItem[];
  mode: QueryMode;
  modelTier: ModelTier;
  loading: boolean;
  onModelTierChange: (value: ModelTier) => void;
  compareEnabled: boolean;
  onCompareToggle: (checked: boolean) => void;
  onQuestionChange: (value: string) => void;
  onExampleSelect: (item: ExampleItem) => void;
  onSubmit: () => void;
}

/**
 * 提问区：文本框 + 示例 + 提交。
 *
 * - `Ctrl / ⌘ + Enter` 提交，避免长问题必须去点按钮；
 * - 示例与提交按钮同排，省一行高度，把纵向空间留给结果；
 * - Mock 模式下示例绑定固定场景（会随请求发送 `mock_scenario`），真实模式下只当普通例句，
 *   两种模式的文案分开，避免用户以为按钮是「安全开关」。
 */
export function QueryComposer({
  question,
  selectedScenario,
  examples,
  mode,
  modelTier,
  loading,
  onModelTierChange,
  compareEnabled,
  onCompareToggle,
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
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 10,
          marginBottom: 10,
          flexWrap: "wrap",
        }}
      >
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          模型
        </Typography.Text>
        <Segmented
          size="small"
          value={modelTier === "strong" ? "strong" : modelTier === "auto" ? "auto" : "weak"}
          onChange={(value) => onModelTierChange(value as ModelTier)}
          options={[
            { label: "自动路由", value: "auto" },
            { label: "弱模型 · DeepSeek", value: "weak" },
            { label: "强模型 · Qwen4-Max", value: "strong" },
          ]}
        />
        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
          {modelTier === "auto"
            ? "先跑弱模型，按 weak_wrong 概率决定是否升级强模型"
            : modelTier === "strong"
              ? "thinking 升级，适合复杂题"
              : "成本优先，适合简单题"}
        </Typography.Text>
      </div>

      <Input.TextArea
        value={question}
        onChange={(event) => onQuestionChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="用一句话描述想查的数据，例如：列出研发部所有员工的姓名、职位和入职日期"
        autoSize={{ minRows: 3, maxRows: 8 }}
        maxLength={1000}
        autoFocus
      />

      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 12,
          marginTop: 12,
          flexWrap: "wrap",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            flex: 1,
            minWidth: 200,
            flexWrap: "wrap",
          }}
        >
          {examples.length > 0 ? (
            <>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {mode === "mock" ? "演示场景" : "示例"}
              </Typography.Text>
              {examples.map((item) => (
                <Tooltip key={item.key} title={item.question}>
                  <Button
                    size="small"
                    type={
                      item.scenario !== null && selectedScenario === item.scenario
                        ? "primary"
                        : "default"
                    }
                    onClick={() => onExampleSelect(item)}
                    style={{ borderRadius: 999, paddingInline: 12 }}
                  >
                    {item.label}
                  </Button>
                </Tooltip>
              ))}
            </>
          ) : null}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <Tooltip title="开启后切换为无防护直连窗口，直接显示未经安全过滤的原始 SQL（仅展示不执行）">
            <label
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                cursor: "pointer",
                userSelect: "none",
              }}
            >
              <Switch size="small" checked={compareEnabled} onChange={onCompareToggle} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                无防护原始 SQL
              </Typography.Text>
            </label>
          </Tooltip>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            Ctrl / ⌘ + Enter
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
      </div>
    </div>
  );
}
