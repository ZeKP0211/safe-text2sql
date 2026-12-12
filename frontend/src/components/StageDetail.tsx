import { Tag, theme, Typography } from "antd";
import { formatDuration } from "../lib/format";
import { expectsModelCall, STAGE_LABELS, STATUS_LABELS } from "../lib/trace";
import { ErrorAlert } from "./ErrorAlert";
import { RawOutputBlock } from "./RawOutputBlock";
import { SqlPanel } from "./SqlPanel";
import type { RepairRecord, StageStatus, TraceEvent } from "../types/api";

const STATUS_COLORS: Record<StageStatus, "success" | "error" | "default"> = {
  success: "success",
  failed: "error",
  blocked: "error",
  skipped: "default",
};

interface StageDetailProps {
  event: TraceEvent;
  /** 修复阶段对应的 `repair_history` 记录；对不上时为 null。 */
  repair: RepairRecord | null;
}

/** 单个阶段的详情：头部指标 → 摘要 → 错误 → 修复对照 → 模型返回。 */
export function StageDetail({ event, repair }: StageDetailProps) {
  const { token } = theme.useToken();

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
        <Tag color={STATUS_COLORS[event.status]} bordered={false}>
          {STATUS_LABELS[event.status]}
        </Tag>
        <Typography.Text strong>{STAGE_LABELS[event.stage] ?? event.stage}</Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {`第 ${event.step_index} 步 · ${formatDuration(event.duration_ms)}`}
        </Typography.Text>
        {event.attempt > 0 ? (
          <Tag color="processing" bordered={false}>{`第 ${event.attempt} 次尝试`}</Tag>
        ) : null}
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
          gap: 12,
        }}
      >
        <SummaryBlock label="输入摘要" text={event.input_summary} />
        <SummaryBlock label="输出摘要" text={event.output_summary} />
      </div>

      {event.error ? <ErrorAlert error={event.error} /> : null}

      {repair ? (
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 12,
            paddingTop: 4,
            borderTop: `1px dashed ${token.colorBorderSecondary}`,
          }}
        >
          <Typography.Text style={{ fontSize: 12, fontWeight: 600 }}>
            {`第 ${repair.attempt} 次修复对照`}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {repair.error_message}
          </Typography.Text>
          <SqlPanel sql={repair.failed_sql} tone="danger" title="失败 SQL" />
          <SqlPanel sql={repair.repaired_sql} title="修复后 SQL" />
        </div>
      ) : null}

      {expectsModelCall(event.stage) ? <RawOutputBlock event={event} /> : null}
    </div>
  );
}

function SummaryBlock({ label, text }: { label: string; text: string }) {
  const { token } = theme.useToken();

  return (
    <div>
      <div style={{ fontSize: 11, color: token.colorTextTertiary, marginBottom: 4 }}>
        {label}
      </div>
      <div
        style={{
          fontSize: 12,
          lineHeight: 1.65,
          color: text ? token.colorText : token.colorTextQuaternary,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
        }}
      >
        {text || "—"}
      </div>
    </div>
  );
}
