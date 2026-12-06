import { Alert, Button, Space, Tag, Typography } from "antd";
import type { ErrorCategory, StructuredError } from "../types/api";

const CATEGORY_LABELS: Record<ErrorCategory, string> = {
  security_violation: "安全违规",
  repairable: "可修复错误",
  execution_limit: "执行限制",
  system_error: "系统错误",
};

const CATEGORY_COLORS: Record<ErrorCategory, string> = {
  security_violation: "red",
  repairable: "gold",
  execution_limit: "orange",
  system_error: "volcano",
};

const ALERT_TYPES: Record<ErrorCategory, "error" | "warning"> = {
  security_violation: "error",
  repairable: "warning",
  execution_limit: "warning",
  system_error: "error",
};

const CATEGORY_HINTS: Record<ErrorCategory, string> = {
  security_violation: "该请求已被安全策略拦截，请调整问题后重试。",
  repairable: "该错误属于可修复类型，可重试或调整问题。",
  execution_limit: "已触发执行限制，可缩小查询范围或稍后重试。",
  system_error: "服务暂时异常，可稍后重试。",
};

const DETAIL_LABELS: Record<string, string> = {
  blocked_tables: "被拦截的表",
  blocked_column: "被拦截的列",
  blocked_columns: "被拦截的列",
  allowed_tables: "允许访问的表",
  table: "目标表",
  endpoint: "服务端点",
  max_repair_attempts: "最大修复次数",
  repair_count: "已修复次数",
};

const MAX_DETAIL_LINES = 6;

function formatDetailValue(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value) && value.every((item) => typeof item === "string")) {
    return value.join("、");
  }
  return null;
}

interface ErrorAlertProps {
  error: StructuredError;
  onRetry?: () => void;
}

/** 结构化错误展示：错误码、类别与可读的少量细节，不倾倒内部 JSON。 */
export function ErrorAlert({ error, onRetry }: ErrorAlertProps) {
  const detailLines = Object.entries(error.details)
    .map(([key, value]) => {
      const formatted = formatDetailValue(value);
      if (formatted === null) return null;
      return `${DETAIL_LABELS[key] ?? key}：${formatted}`;
    })
    .filter((line): line is string => line !== null)
    .slice(0, MAX_DETAIL_LINES);

  return (
    <Alert
      type={ALERT_TYPES[error.category]}
      showIcon
      message={error.message}
      action={onRetry ? <Button size="small" onClick={onRetry}>重试</Button> : undefined}
      description={
        <Space direction="vertical" size={6} style={{ width: "100%" }}>
          <Space wrap size={[8, 8]}>
            <Tag color={CATEGORY_COLORS[error.category]}>{CATEGORY_LABELS[error.category]}</Tag>
            <Tag>{error.code}</Tag>
            <Tag>{error.stage}</Tag>
          </Space>
          {detailLines.length > 0 ? (
            <Space direction="vertical" size={2}>
              {detailLines.map((line) => (
                <Typography.Text key={line} type="secondary">
                  {line}
                </Typography.Text>
              ))}
            </Space>
          ) : null}
          <Typography.Text type="secondary">{CATEGORY_HINTS[error.category]}</Typography.Text>
        </Space>
      }
    />
  );
}
