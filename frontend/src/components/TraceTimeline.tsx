import { Collapse, Space, Tag, Timeline, Typography } from "antd";
import type {
  RepairRecord,
  StageName,
  StageStatus,
  TraceEvent,
} from "../types/api";
import { SqlPanel } from "./SqlPanel";

const STAGE_LABELS: Record<StageName, string> = {
  schema_provider: "Schema 加载",
  sql_generator: "SQL 生成",
  sql_validator: "SQL 校验",
  query_executor: "查询执行",
  sql_repairer: "SQL 修复",
  result_presenter: "结果呈现",
};

const STATUS_LABELS: Record<StageStatus, string> = {
  success: "成功",
  failed: "失败",
  blocked: "拦截",
  skipped: "跳过",
};

const STATUS_COLORS: Record<StageStatus, string> = {
  success: "green",
  failed: "red",
  blocked: "red",
  skipped: "default",
};

const DOT_COLORS: Record<StageStatus, string> = {
  success: "green",
  failed: "red",
  blocked: "red",
  skipped: "gray",
};

interface TraceTimelineProps {
  events: TraceEvent[];
  repairs: RepairRecord[];
}

/** 执行轨迹：按 step_index 展示阶段状态、耗时与错误，并对比修复前后 SQL。 */
export function TraceTimeline({ events, repairs }: TraceTimelineProps) {
  if (events.length === 0) return null;

  const sortedEvents = [...events].sort((left, right) => left.step_index - right.step_index);
  const repairItems = repairs.map((record) => ({
    key: `repair-${record.attempt}`,
    label: `第 ${record.attempt} 次修复 · ${record.error_code}`,
    children: (
      <Space direction="vertical" size="small" style={{ width: "100%" }}>
        <Typography.Text type="secondary">{record.error_message}</Typography.Text>
        <SqlPanel sql={record.failed_sql} tone="danger" title="失败 SQL" />
        <SqlPanel sql={record.repaired_sql} title="修复后 SQL" />
      </Space>
    ),
  }));

  return (
    <Space direction="vertical" size="small" style={{ width: "100%" }}>
      <Typography.Text type="secondary">
        {`执行轨迹：${sortedEvents.length} 步${repairs.length > 0 ? ` · 修复 ${repairs.length} 次` : ""}`}
      </Typography.Text>

      <Timeline
        items={sortedEvents.map((event) => ({
          key: `${event.step_index}-${event.attempt}`,
          color: event.attempt > 0 ? "blue" : DOT_COLORS[event.status],
          children: <TraceStep event={event} />,
        }))}
      />

      {repairs.length > 0 ? (
        <Collapse
          size="small"
          items={repairItems}
          defaultActiveKey={[`repair-${repairs[0].attempt}`]}
        />
      ) : null}
    </Space>
  );
}

function TraceStep({ event }: { event: TraceEvent }) {
  const summaryStyle = { fontSize: 12, wordBreak: "break-all" as const };

  return (
    <Space direction="vertical" size={4} style={{ width: "100%" }}>
      <Space wrap size={[6, 4]}>
        <Tag color={STATUS_COLORS[event.status]}>{STATUS_LABELS[event.status]}</Tag>
        <Typography.Text strong>{STAGE_LABELS[event.stage] ?? event.stage}</Typography.Text>
        <Typography.Text type="secondary">{`#${event.step_index}`}</Typography.Text>
        {event.attempt > 0 ? <Tag color="blue">{`第 ${event.attempt} 次尝试`}</Tag> : null}
        <Typography.Text type="secondary">{`${Math.round(event.duration_ms)} ms`}</Typography.Text>
      </Space>

      <Typography.Text type="secondary" style={summaryStyle}>
        {`输入：${event.input_summary}`}
      </Typography.Text>
      <Typography.Text type="secondary" style={summaryStyle}>
        {`输出：${event.output_summary}`}
      </Typography.Text>

      {event.error ? (
        <Typography.Text type="danger" style={summaryStyle}>
          {`${event.error.code}：${event.error.message}`}
        </Typography.Text>
      ) : null}
    </Space>
  );
}
