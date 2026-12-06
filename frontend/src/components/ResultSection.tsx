import { Alert, Card, Empty, Skeleton, Space, Tag, Typography } from "antd";
import type { ChartType, ErrorCategory, PipelineStatus, QueryResponse } from "../types/api";
import type { RequestFailure } from "../types/ui";
import { ResultViewer } from "./ResultViewer";
import { SqlPanel } from "./SqlPanel";

const STATUS_META: Record<PipelineStatus, { color: string; label: string }> = {
  success: { color: "green", label: "成功" },
  blocked: { color: "red", label: "已拦截" },
  failed: { color: "orange", label: "查询失败" },
};

const CATEGORY_LABELS: Record<ErrorCategory, string> = {
  security_violation: "安全违规",
  repairable: "可修复",
  execution_limit: "执行限制",
  system_error: "系统错误",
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
}

/** 查询结果区：状态标签、错误/截断提示、SQL、结果表格。 */
export function ResultSection({ loading, response, failure }: ResultSectionProps) {
  return (
    <Card title="查询结果">
      {loading ? <Skeleton active paragraph={{ rows: 6 }} /> : null}

      {!loading && failure ? (
        <Alert type="error" showIcon message={failure.message} description={failure.detail} />
      ) : null}

      {!loading && !response && !failure ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="输入问题后点击查询，或选择上方示例问题" />
      ) : null}

      {!loading && response ? <ResponseDetail response={response} /> : null}
    </Card>
  );
}

function ResponseDetail({ response }: { response: QueryResponse }) {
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
        <Alert
          type={response.status === "blocked" ? "error" : "warning"}
          showIcon
          message={error.message}
          description={
            <Space wrap size={[8, 8]}>
              <Tag>{error.code}</Tag>
              <Tag>{CATEGORY_LABELS[error.category]}</Tag>
            </Space>
          }
        />
      ) : null}

      {data?.truncated ? (
        <Alert type="warning" showIcon message={`结果已截断，当前仅展示前 ${data.rows.length} 行`} />
      ) : null}

      {response.sql ? <SqlPanel sql={response.sql} /> : null}

      {data ? <ResultViewer key={response.trace_id} data={data} /> : null}

      {data?.chart_config ? (
        <Typography.Text type="secondary">
          {`推荐展示：${CHART_LABELS[data.chart_config.chart_type]}`}
          {data.chart_config.reason ? `（${data.chart_config.reason}）` : ""}
        </Typography.Text>
      ) : null}
    </Space>
  );
}
