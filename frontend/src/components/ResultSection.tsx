import { Alert, Button, Card, Empty, Skeleton, Space, Tag, Typography } from "antd";
import type { ChartType, PipelineStatus, QueryResponse } from "../types/api";
import type { RequestFailure } from "../types/ui";
import { ErrorAlert } from "./ErrorAlert";
import { ResultViewer } from "./ResultViewer";
import { SqlPanel } from "./SqlPanel";
import { TraceTimeline } from "./TraceTimeline";
import { Warnings } from "./Warnings";

const STATUS_META: Record<PipelineStatus, { color: string; label: string }> = {
  success: { color: "green", label: "成功" },
  blocked: { color: "red", label: "已拦截" },
  failed: { color: "orange", label: "查询失败" },
};

const CHART_LABELS: Record<ChartType, string> = {
  table: "表格",
  bar: "柱状图",
  line: "折线图",
  pie: "饼图",
};

interface ResultSectionProps {
  loading: boolean;
  response: QueryResponse | null;
  failure: RequestFailure | null;
  onRetry?: () => void;
  /** 历史快照模式：给出记录时间，渲染「非实时结果」提示条。 */
  historical?: { at: number };
}

/** 查询结果区：状态标签、错误/截断提示、SQL、结果表格。 */
export function ResultSection({
  loading,
  response,
  failure,
  onRetry,
  historical,
}: ResultSectionProps) {
  return (
    <Card title="查询结果">
      {historical ? (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={`正在查看历史快照 · ${new Date(historical.at).toLocaleString("zh-CN", {
            hour12: false,
          })} · 非实时结果`}
        />
      ) : null}

      {loading ? <Skeleton active paragraph={{ rows: 6 }} /> : null}

      {!loading && failure ? (
        <Alert
          type="error"
          showIcon
          message={failure.message}
          description={failure.detail}
          action={onRetry ? <Button size="small" onClick={onRetry}>重试</Button> : undefined}
        />
      ) : null}

      {!loading && !response && !failure ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="输入问题后点击查询，或选择上方示例问题" />
      ) : null}

      {!loading && response ? <ResponseDetail response={response} onRetry={onRetry} /> : null}
    </Card>
  );
}

function ResponseDetail({ response, onRetry }: { response: QueryResponse; onRetry?: () => void }) {
  const statusMeta = STATUS_META[response.status];
  const data = response.data ?? null;
  const error = response.error ?? null;

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Space wrap size={[8, 8]}>
        <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
        {data ? <Tag>{`${data.row_count} 行`}</Tag> : null}
        <Tag>{`耗时 ${Math.round(response.total_duration_ms)} ms`}</Tag>
        {response.repair_count > 0 ? <Tag color="blue">{`修复 ${response.repair_count} 次`}</Tag> : null}
        <Tag>{response.trace_id}</Tag>
      </Space>

      {error ? (
        <ErrorAlert
          error={error}
          onRetry={
            response.status === "failed" || error.category === "execution_limit"
              ? onRetry
              : undefined
          }
        />
      ) : null}

      <Warnings
        warnings={response.risk_warnings}
        truncated={data?.truncated ?? false}
        rowCount={data?.rows.length ?? 0}
      />

      {response.sql ? (
        <SqlPanel sql={response.sql} tone={response.status === "blocked" ? "danger" : "default"} />
      ) : null}

      {data ? <ResultViewer key={response.trace_id} data={data} /> : null}

      {data?.chart_config ? (
        <Typography.Text type="secondary">
          {`推荐展示：${CHART_LABELS[data.chart_config.chart_type]}`}
          {data.chart_config.reason ? `（${data.chart_config.reason}）` : ""}
        </Typography.Text>
      ) : null}

      {response.trace.length > 0 ? (
        <TraceTimeline events={response.trace} repairs={response.repair_history} />
      ) : null}
    </Space>
  );
}
