import { Alert, Space, Tag, Typography } from "antd";
import type { ErrorCategory, StructuredError } from "../types/api";

const CATEGORY_LABELS: Record<ErrorCategory, string> = {
  security_violation: "安全违规",
  repairable: "可修复错误",
  execution_limit: "执行限制",
  system_error: "系统错误",
};

const CATEGORY_STATUS: Record<ErrorCategory, "error" | "warning"> = {
  security_violation: "error",
  repairable: "warning",
  execution_limit: "warning",
  system_error: "error",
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

/**
 * 结构化错误展示：错误码、类别与可读的少量细节，不倾倒内部 JSON。
 *
 * 错误码与所属阶段降为脚注样式——答辩时有用，日常阅读不抢注意力。
 */
export function ErrorAlert({ error }: ErrorAlertProps) {
  const isNonSql =
    error.code === "VALIDATION_ERROR" && error.details?.reason === "non_sql_query";

  const alertType = isNonSql ? "info" : ALERT_TYPES[error.category];
  const tagColor = isNonSql ? "blue" : CATEGORY_STATUS[error.category];
  const categoryLabel = isNonSql ? "非 SQL 查询" : CATEGORY_LABELS[error.category];
  const categoryHint = isNonSql
    ? "请输入与当前数据库业务数据相关的问题（如筛选、统计、排名或趋势查询）。"
    : CATEGORY_HINTS[error.category];

  const detailLines = isNonSql
    ? []
    : Object.entries(error.details)
        .map(([key, value]) => {
          const formatted = formatDetailValue(value);
          if (formatted === null) return null;
          return `${DETAIL_LABELS[key] ?? key}：${formatted}`;
        })
        .filter((line): line is string => line !== null)
        .slice(0, MAX_DETAIL_LINES);

  return (
    <Alert
      type={alertType}
      showIcon
      message={error.message}
      description={
        <Space direction="vertical" size={6} style={{ width: "100%" }}>
          <Space wrap size={[8, 6]} align="center">
            <Tag color={tagColor} bordered={false}>
              {categoryLabel}
            </Tag>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {categoryHint}
            </Typography.Text>
          </Space>

          {detailLines.length > 0 ? (
            <Space direction="vertical" size={2}>
              {detailLines.map((line) => (
                <Typography.Text key={line} style={{ fontSize: 12 }}>
                  {line}
                </Typography.Text>
              ))}
            </Space>
          ) : null}

          <Typography.Text style={{ fontSize: 11, opacity: 0.65 }}>
            {`${error.code} · 阶段 ${error.stage}`}
          </Typography.Text>
        </Space>
      }
    />
  );
}
