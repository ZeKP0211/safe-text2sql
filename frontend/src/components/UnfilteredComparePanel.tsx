import { Alert, Empty, Skeleton, Space, Tag, theme, Typography } from "antd";
import { formatDuration } from "../lib/format";
import type { UnfilteredSqlPreview } from "../types/api";
import { SqlPanel } from "./SqlPanel";

interface UnfilteredComparePanelProps {
  loading: boolean;
  preview: UnfilteredSqlPreview | null;
  error: string | null;
}

/**
 * 无防护直连对照窗口：直接展示未经安全过滤与拦截的原始生成 SQL（不展示风险警示，后端不执行）。
 */
export function UnfilteredComparePanel({
  loading,
  preview,
  error,
}: UnfilteredComparePanelProps) {
  const { token } = theme.useToken();

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
          flexWrap: "wrap",
          paddingBottom: 10,
          borderBottom: `1px solid ${token.colorBorderSecondary}`,
        }}
      >
        <Typography.Text strong style={{ fontSize: 15 }}>
          无防护直连模式（原始 SQL）
        </Typography.Text>
        <Tag bordered={false} color="default" style={{ margin: 0 }}>
          未经过滤拦截 · 仅展示不执行
        </Tag>
      </div>

      {loading ? (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            正在直接生成原始 SQL…
          </Typography.Text>
          <Skeleton active paragraph={{ rows: 5 }} title={false} />
        </Space>
      ) : null}

      {!loading && error ? (
        <Alert type="error" showIcon message="原始 SQL 生成失败" description={error} />
      ) : null}

      {!loading && !error && !preview ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="输入问题后点击查询，将直接展示模型未经安全过滤生成的原始 SQL"
        />
      ) : null}

      {!loading && !error && preview ? (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          {preview.raw_sql ? (
            <SqlPanel
              sql={preview.raw_sql}
              tone="default"
              title="原始生成的 SQL（未经过滤拦截）"
            />
          ) : (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="模型未返回 SQL 内容" />
          )}

          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {`耗时 ${formatDuration(preview.duration_ms)}`}
            {preview.model ? ` · 模型 ${preview.model}` : ""}
          </Typography.Text>
        </Space>
      ) : null}
    </Space>
  );
}
