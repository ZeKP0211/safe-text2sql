import { Alert, Space, Tag, Tooltip, Typography } from "antd";
import type { RiskWarning } from "../types/api";

const SEVERITY_STATUS: Record<RiskWarning["severity"], "processing" | "warning" | "error"> = {
  low: "processing",
  medium: "warning",
  high: "error",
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

/** 风险与截断提示：级别用统一的状态色区分，详情放 Tooltip，不占用主界面。 */
export function Warnings({ warnings, truncated, rowCount }: WarningsProps) {
  if (!truncated && warnings.length === 0) return null;

  return (
    <Space direction="vertical" size={8} style={{ width: "100%" }}>
      {truncated ? (
        <Alert
          type="warning"
          showIcon
          message={`结果已截断，当前仅展示前 ${rowCount} 行`}
          description="缩小查询范围（加条件或减少列）可以看到完整结果。"
        />
      ) : null}

      {warnings.length > 0 ? (
        <Space wrap size={[6, 6]} align="center">
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            风险提示
          </Typography.Text>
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
              <Tag color={SEVERITY_STATUS[warning.severity]} bordered={false}>
                {`${warning.code} · ${SEVERITY_LABELS[warning.severity]}风险`}
              </Tag>
            </Tooltip>
          ))}
        </Space>
      ) : null}
    </Space>
  );
}
