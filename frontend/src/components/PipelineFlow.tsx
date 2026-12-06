import { Collapse, Popover, Space, Tag, theme, Typography } from "antd";
import { formatDuration } from "../lib/format";
import { SqlPanel } from "./SqlPanel";
import type {
  RepairRecord,
  StageName,
  StageStatus,
  TraceEvent,
} from "../types/api";

const STAGE_LABELS: Record<StageName, string> = {
  schema_provider: "Schema",
  sql_generator: "生成",
  sql_validator: "校验",
  query_executor: "执行",
  sql_repairer: "修复",
  result_presenter: "呈现",
};

const STATUS_LABELS: Record<StageStatus, string> = {
  success: "成功",
  failed: "失败",
  blocked: "拦截",
  skipped: "跳过",
};

interface PipelineFlowProps {
  events: TraceEvent[];
  repairs: RepairRecord[];
  totalMs: number;
}

/**
 * 执行管道：把 trace 画成一条横向阶段流，顺序与架构图一致。
 *
 * - 每条阶段按状态着色，长度均分，耗时写在下方；
 * - 修复回溯的步骤带「第 N 次」标记，并用蓝色区分；
 * - 详细的输入/输出摘要放进 Popover，不再把机器摘要铺满主界面；
 * - 修复前后的 SQL 对照留在下方折叠区，答辩时需要摊开看。
 */
export function PipelineFlow({ events, repairs, totalMs }: PipelineFlowProps) {
  const { token } = theme.useToken();
  if (events.length === 0) return null;

  const sorted = [...events].sort((left, right) => left.step_index - right.step_index);

  const colorOf = (status: StageStatus) => {
    if (status === "success") return token.colorSuccess;
    if (status === "skipped") return token.colorTextQuaternary;
    return token.colorError;
  };

  const repairItems = repairs.map((record) => ({
    key: `repair-${record.attempt}`,
    label: (
      <Space size={8}>
        <Tag color="processing" bordered={false}>
          {`第 ${record.attempt} 次修复`}
        </Tag>
        <Typography.Text style={{ fontSize: 12 }}>{record.error_code}</Typography.Text>
      </Space>
    ),
    children: (
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {record.error_message}
        </Typography.Text>
        <SqlPanel sql={record.failed_sql} tone="danger" title="失败 SQL" />
        <SqlPanel sql={record.repaired_sql} title="修复后 SQL" />
      </Space>
    ),
  }));

  return (
    <div>
      <div
        style={{
          display: "flex",
          alignItems: "baseline",
          justifyContent: "space-between",
          marginBottom: 12,
        }}
      >
        <Space size={8} align="baseline">
          <Typography.Text strong>执行管道</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {`${sorted.length} 步 · ${formatDuration(totalMs)}`}
          </Typography.Text>
        </Space>
        {repairs.length > 0 ? (
          <Tag color="processing" bordered={false}>{`修复 ${repairs.length} 次`}</Tag>
        ) : null}
      </div>

      <div
        style={{
          display: "flex",
          gap: 10,
          overflowX: "auto",
          paddingBottom: 2,
        }}
      >
        {sorted.map((event) => {
          const retried = event.attempt > 0;
          return (
            <Popover
              key={`${event.step_index}-${event.attempt}`}
              placement="bottomLeft"
              title={`${STAGE_LABELS[event.stage] ?? event.stage} · 第 ${event.step_index} 步`}
              content={<StepDetail event={event} />}
            >
              <div style={{ flex: "1 0 88px", minWidth: 88, cursor: "help" }}>
                <div
                  style={{
                    height: 3,
                    borderRadius: 2,
                    background: retried ? token.colorInfo : colorOf(event.status),
                    opacity: event.status === "skipped" ? 0.35 : 1,
                  }}
                />
                <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 4 }}>
                  <span
                    style={{
                      fontSize: 12,
                      fontWeight: 600,
                      color: token.colorText,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {STAGE_LABELS[event.stage] ?? event.stage}
                  </span>
                  {retried ? (
                    <span style={{ fontSize: 10, color: token.colorInfo }}>{`#${event.attempt}`}</span>
                  ) : null}
                </div>
                <div style={{ fontSize: 11, color: token.colorTextTertiary, marginTop: 2 }}>
                  {formatDuration(event.duration_ms)}
                </div>
              </div>
            </Popover>
          );
        })}
      </div>

      {repairItems.length > 0 ? (
        <Collapse
          size="small"
          ghost
          style={{ marginTop: 12 }}
          items={repairItems}
          defaultActiveKey={[`repair-${repairs[0].attempt}`]}
        />
      ) : null}
    </div>
  );
}

function StepDetail({ event }: { event: TraceEvent }) {
  const { token } = theme.useToken();
  const lineStyle = { fontSize: 12, lineHeight: 1.6, wordBreak: "break-all" as const };

  return (
    <div style={{ maxWidth: 320 }}>
      <div style={{ marginBottom: 6 }}>
        <Tag bordered={false}>{STATUS_LABELS[event.status]}</Tag>
        <span style={{ fontSize: 12, color: token.colorTextTertiary }}>
          {formatDuration(event.duration_ms)}
        </span>
      </div>
      <div style={lineStyle}>输入：{event.input_summary}</div>
      <div style={lineStyle}>输出：{event.output_summary}</div>
      {event.error ? (
        <div style={{ ...lineStyle, color: token.colorError }}>
          {event.error.code}：{event.error.message}
        </div>
      ) : null}
    </div>
  );
}
