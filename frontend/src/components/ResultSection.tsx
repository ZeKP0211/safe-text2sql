import { useEffect, useRef, useState } from "react";
import {
  Alert,
  App as AntdApp,
  Badge,
  Button,
  Empty,
  Space,
  Spin,
  Tag,
  theme,
  Tooltip,
  Typography,
} from "antd";
import { copyText } from "../lib/clipboard";
import { buildCsv, downloadTextFile, timestampedName } from "../lib/csv";
import { formatCount, formatDateTime, formatDuration } from "../lib/format";
import { pickDefaultOpenKey, pickJumpTarget } from "../lib/trace";
import { ErrorAlert } from "./ErrorAlert";
import { PipelineFlow } from "./PipelineFlow";
import { ResultViewer } from "./ResultViewer";
import { SqlPanel } from "./SqlPanel";
import { Warnings } from "./Warnings";
import {
  IconCopy,
  IconDownload,
  IconRefresh,
  IconShield,
  IconSparkle,
  IconTable,
  IconClock,
} from "./icons";
import type { ChartType, PipelineStatus, QueryResponse } from "../types/api";
import type { RequestFailure } from "../types/ui";

type BadgeStatus = "success" | "processing" | "default" | "error" | "warning";

const STATUS_META: Record<PipelineStatus, { badge: BadgeStatus; label: string }> = {
  success: { badge: "success", label: "查询成功" },
  blocked: { badge: "error", label: "已安全拦截" },
  failed: { badge: "warning", label: "查询失败" },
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
  /** 退出快照回看、回到实时结果。 */
  onExitSnapshot?: () => void;
}

/**
 * 结果区：状态概览 → 错误/风险 → 结果 → 执行管道 → SQL。
 *
 * 空态、加载态、请求失败态各自独立成块，任何时刻最多一个主提示，避免「红黄一片」。
 */
export function ResultSection({
  loading,
  response,
  failure,
  onRetry,
  historical,
  onExitSnapshot,
}: ResultSectionProps) {
  return (
    <div>
      {historical ? <SnapshotBar at={historical.at} onExit={onExitSnapshot} /> : null}

      {loading ? <RunningState /> : null}

      {!loading && failure ? <FailureState failure={failure} onRetry={onRetry} /> : null}

      {!loading && !failure && response ? (
        <ResponseDetail response={response} onRetry={onRetry} />
      ) : null}

      {!loading && !failure && !response ? <IdleState /> : null}
    </div>
  );
}

function SnapshotBar({ at, onExit }: { at: number; onExit?: () => void }) {
  const { token } = theme.useToken();

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 12,
        flexWrap: "wrap",
        padding: "10px 14px",
        marginBottom: 18,
        borderRadius: token.borderRadius,
        background: token.colorInfoBg,
        border: `1px solid ${token.colorInfoBorder}`,
      }}
    >
      <Space size={8} align="center">
        <IconClock size={15} style={{ color: token.colorInfo }} />
        <Typography.Text style={{ fontSize: 13 }}>
          {`正在查看历史快照 · ${formatDateTime(at)} · 非实时结果`}
        </Typography.Text>
      </Space>
      {onExit ? (
        <Button size="small" onClick={onExit}>
          返回实时结果
        </Button>
      ) : null}
    </div>
  );
}

function RunningState() {
  const { token } = theme.useToken();
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const timer = window.setInterval(() => setElapsed((value) => value + 100), 100);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div style={{ padding: "64px 12px", textAlign: "center" }}>
      <Spin size="large" />
      <div style={{ marginTop: 20, fontSize: 15, fontWeight: 600 }}>正在执行安全管道</div>
      <div style={{ marginTop: 6, fontSize: 12, color: token.colorTextTertiary }}>
        执行顺序：Schema → 生成 → 校验 → 执行 → 呈现
      </div>
      <div
        style={{
          marginTop: 12,
          fontSize: 12,
          color: token.colorTextTertiary,
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {`已用 ${(elapsed / 1000).toFixed(1)} s`}
      </div>
    </div>
  );
}

function FailureState({
  failure,
  onRetry,
}: {
  failure: RequestFailure;
  onRetry?: () => void;
}) {
  const { token } = theme.useToken();

  return (
    <div style={{ paddingTop: 8 }}>
      <Alert
        type="error"
        showIcon
        message={failure.message}
        description={failure.detail}
        action={
          onRetry ? (
            <Button size="small" onClick={onRetry}>
              重试
            </Button>
          ) : undefined
        }
      />
      <div style={{ marginTop: 14, fontSize: 12, color: token.colorTextTertiary }}>
        确认后端已启动（/health 可访问），或换一个问题再试。
      </div>
    </div>
  );
}

function IdleState() {
  const { token } = theme.useToken();

  const points = [
    {
      icon: <IconSparkle size={16} />,
      title: "自然语言提问",
      desc: "不用写 SQL，描述你要的数据",
    },
    {
      icon: <IconShield size={16} />,
      title: "先校验再执行",
      desc: "越权与危险语句会被拦截并解释",
    },
    {
      icon: <IconTable size={16} />,
      title: "结果可带走",
      desc: "表格、图表与 CSV 导出",
    },
  ];

  return (
    <div style={{ padding: "56px 12px 40px", textAlign: "center" }}>
      <div
        style={{
          width: 52,
          height: 52,
          margin: "0 auto",
          borderRadius: 16,
          background: `linear-gradient(135deg, ${token.colorPrimary} 0%, ${token.colorInfoActive} 100%)`,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <IconSparkle size={24} style={{ color: token.colorTextLightSolid }} />
      </div>

      <div style={{ fontSize: 18, fontWeight: 600, marginTop: 18 }}>
        问一句话，看到安全的答案
      </div>
      <div style={{ marginTop: 6, fontSize: 13, color: token.colorTextTertiary }}>
        系统把自然语言转成 SQL，先过安全校验再执行
      </div>

      <div
        style={{
          display: "flex",
          gap: 12,
          justifyContent: "center",
          flexWrap: "wrap",
          marginTop: 28,
        }}
      >
        {points.map((point) => (
          <div
            key={point.title}
            style={{
              width: 184,
              textAlign: "left",
              padding: "14px 16px",
              borderRadius: token.borderRadius,
              border: `1px solid ${token.colorBorderSecondary}`,
              background: token.colorFillQuaternary,
            }}
          >
            <div style={{ color: token.colorPrimary }}>{point.icon}</div>
            <div style={{ fontWeight: 600, fontSize: 13, marginTop: 10 }}>{point.title}</div>
            <div style={{ fontSize: 12, color: token.colorTextTertiary, marginTop: 2 }}>
              {point.desc}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ResponseDetail({
  response,
  onRetry,
}: {
  response: QueryResponse;
  onRetry?: () => void;
}) {
  const { token } = theme.useToken();
  const data = response.data ?? null;
  const error = response.error ?? null;

  const [openStepKey, setOpenStepKey] = useState<string | null>(() =>
    pickDefaultOpenKey(response.trace, response.repair_history)
  );
  const pipelineRef = useRef<HTMLDivElement | null>(null);

  const jump = response.trace.length > 0 ? pickJumpTarget(response.trace) : null;

  const handleJump = (key: string) => {
    setOpenStepKey(key);
    pipelineRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };

  return (
    <Space direction="vertical" size={18} style={{ width: "100%" }}>
      <StatusStrip response={response} onRetry={onRetry} jump={jump} onJump={handleJump} />

      {error ? <ErrorAlert error={error} /> : null}

      <Warnings
        warnings={response.risk_warnings}
        truncated={data?.truncated ?? false}
        rowCount={data?.rows.length ?? 0}
      />

      {data ? (
        <ResultViewer data={data} />
      ) : response.status === "success" ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="查询成功但没有返回结果集" />
      ) : null}

      {data?.chart_config ? (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {`推荐展示：${CHART_LABELS[data.chart_config.chart_type]}`}
          {data.chart_config.reason ? `（${data.chart_config.reason}）` : ""}
        </Typography.Text>
      ) : null}

      {response.sql ? (
        <SqlPanel sql={response.sql} tone={response.status === "blocked" ? "danger" : "default"} />
      ) : null}

      {response.trace.length > 0 ? (
        <div
          ref={pipelineRef}
          style={{
            paddingTop: 16,
            borderTop: `1px solid ${token.colorBorderSecondary}`,
          }}
        >
          <PipelineFlow
            events={response.trace}
            repairs={response.repair_history}
            totalMs={response.total_duration_ms}
            openKey={openStepKey}
            onOpenChange={setOpenStepKey}
          />
        </div>
      ) : null}
    </Space>
  );
}

function StatusStrip({
  response,
  onRetry,
  jump,
  onJump,
}: {
  response: QueryResponse;
  onRetry?: () => void;
  /** 管道里最值得看的一步；点击后滚到管道并展开。 */
  jump: { key: string; label: string } | null;
  onJump: (key: string) => void;
}) {
  const { token } = theme.useToken();
  const { message } = AntdApp.useApp();
  const data = response.data ?? null;
  const isNonSql =
    response.status === "failed" &&
    response.error?.code === "VALIDATION_ERROR" &&
    response.error?.details?.reason === "non_sql_query";
  const meta = isNonSql
    ? { badge: "default" as BadgeStatus, label: "与 SQL 查询无关" }
    : STATUS_META[response.status];

  const metrics: Array<{ label: string; value: string }> = [];
  if (data) metrics.push({ label: "行数", value: formatCount(data.rows.length) });
  metrics.push({ label: "耗时", value: formatDuration(response.total_duration_ms) });
  if (response.repair_count > 0) {
    metrics.push({ label: "修复", value: `${response.repair_count} 次` });
  }

  const handleExport = () => {
    if (!data) return;
    const csv = buildCsv(data.columns, data.rows);
    downloadTextFile(timestampedName("query-result", "csv"), `\ufeff${csv}`);
    message.success(`已导出 ${data.rows.length} 行`);
  };

  const handleCopySql = () => {
    if (!response.sql) return;
    void copyText(response.sql).then((succeeded) => {
      if (succeeded) message.success("SQL 已复制");
      else message.error("复制失败，请手动选择文本");
    });
  };

  const showRetry = onRetry !== undefined && response.status !== "blocked" && !isNonSql;

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 12,
        flexWrap: "wrap",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 18, flexWrap: "wrap" }}>
        <Space size={8} align="center">
          <Badge status={meta.badge} />
          <span style={{ fontWeight: 600, fontSize: 15 }}>{meta.label}</span>
          {response.routed_tier ? (
            <Tooltip title={response.route_reason ?? ""}>
              <Tag
                color={response.routed_tier === "strong" ? "blue" : "green"}
                bordered={false}
              >
                {`自动路由 · ${response.routed_tier === "strong" ? "升级强模型" : "采用弱模型"}`}
              </Tag>
            </Tooltip>
          ) : null}
        </Space>

        {metrics.map((metric) => (
          <span
            key={metric.label}
            style={{ display: "inline-flex", alignItems: "baseline", gap: 4 }}
          >
            <span style={{ fontSize: 11, color: token.colorTextTertiary }}>{metric.label}</span>
            <span
              style={{ fontSize: 13, fontWeight: 600, fontVariantNumeric: "tabular-nums" }}
            >
              {metric.value}
            </span>
          </span>
        ))}
      </div>

      <Space size={8} wrap>
        {jump ? (
          <Button size="small" type="text" onClick={() => onJump(jump.key)}>
            {`${jump.label} ▸`}
          </Button>
        ) : null}

        {data && data.rows.length > 0 ? (
          <Tooltip title="导出为 CSV，Excel 可直接打开">
            <Button size="small" icon={<IconDownload size={14} />} onClick={handleExport}>
              导出
            </Button>
          </Tooltip>
        ) : null}

        {response.sql ? (
          <Button size="small" icon={<IconCopy size={14} />} onClick={handleCopySql}>
            复制 SQL
          </Button>
        ) : null}

        {showRetry ? (
          <Button size="small" type="text" icon={<IconRefresh size={14} />} onClick={onRetry}>
            重试
          </Button>
        ) : null}

        <Tooltip title={`trace_id：${response.trace_id}`}>
          <Typography.Text
            type="secondary"
            style={{ fontSize: 11, fontFamily: token.fontFamilyCode }}
          >
            {response.trace_id.length > 16
              ? `${response.trace_id.slice(0, 12)}…`
              : response.trace_id}
          </Typography.Text>
        </Tooltip>
      </Space>
    </div>
  );
}
