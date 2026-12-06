import { Alert, Space, Tag, Typography } from "antd";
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

const DETAIL_LABELS: Record<string, string> = {
  blocked_tables: "被拦截的表",
  allowed_tables: "允许访问的表",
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
}

/** 结构化错误展示：错误码、类别与可读的少量细节，不倾倒内部 JSON。 */
export function ErrorAlert({ error }: ErrorAlertProps) {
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
        </Space>
      }
    />
  );
}
