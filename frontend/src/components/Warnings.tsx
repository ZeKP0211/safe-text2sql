import { Alert, Space, Tag, Tooltip, Typography } from "antd";
import type { RiskWarning } from "../types/api";

const SEVERITY_COLORS: Record<RiskWarning["severity"], string> = {
  low: "blue",
  medium: "orange",
  high: "red",
};

const SEVERITY_LABELS: Record<RiskWarning["severity"], string> = {
  low: "低",
  medium: "中",
  high: "高",
};

interface WarningsProps {
  warnings: RiskWarning[];
  truncated: boolean;
  rowCount: number;
}

/** 风险与截断提示：级别用颜色区分，详情放 Tooltip，不占用主界面。 */
export function Warnings({ warnings, truncated, rowCount }: WarningsProps) {
  if (!truncated && warnings.length === 0) return null;

  return (
    <Space direction="vertical" size="small" style={{ width: "100%" }}>
      {truncated ? (
        <Alert type="warning" showIcon message={`结果已截断，当前仅展示前 ${rowCount} 行`} />
      ) : null}

      {warnings.length > 0 ? (
        <Space wrap size={[8, 8]}>
          <Typography.Text type="secondary">风险提示：</Typography.Text>
          {warnings.map((warning, index) => (
            <Tooltip
              key={`${warning.code}-${index}`}
              title={
                <Space direction="vertical" size={2}>
                  <span>{warning.message}</span>
                  {warning.detail ? <span>{warning.detail}</span> : null}
                </Space>
              }
            >
              <Tag color={SEVERITY_COLORS[warning.severity]}>
                {`${warning.code}（${SEVERITY_LABELS[warning.severity]}风险）`}
              </Tag>
            </Tooltip>
          ))}
        </Space>
      ) : null}
    </Space>
  );
}
