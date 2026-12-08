import { useCallback, useState } from "react";
import { Alert, Empty, Segmented, theme, Typography } from "antd";
import { EChart } from "./EChart";
import { ResultTable } from "./ResultTable";
import { IconChart, IconTable } from "./icons";
import type { PresentationResult } from "../types/api";

type ResultView = "table" | "chart";

const VIEW_OPTIONS = [
  { label: "表格", value: "table", icon: <IconTable size={13} /> },
  { label: "图表", value: "chart", icon: <IconChart size={13} /> },
];

interface ResultViewerProps {
  data: PresentationResult;
}

/**
 * 结果展示：表格 / 图表切换。
 *
 * - 没有 `echarts_option` 时不显示切换器；
 * - 默认有图看图表、无图看表格；
 * - 图表初始化失败时回退表格并给出提示，可切回图表重试。
 */
export function ResultViewer({ data }: ResultViewerProps) {
  const { token } = theme.useToken();
  const chartOption = data.chart_config?.echarts_option ?? null;
  const hasChart = chartOption !== null && data.rows.length > 0;
  const [view, setView] = useState<ResultView>(
    hasChart && data.chart_config?.chart_type !== "table" ? "chart" : "table"
  );
  const [chartError, setChartError] = useState<string | null>(null);

  const handleChartError = useCallback((message: string) => {
    setChartError(message);
  }, []);

  if (data.rows.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的数据" />;
  }

  const activeView: ResultView = chartError ? "table" : view;

  return (
    <div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          marginBottom: 12,
        }}
      >
        {hasChart ? (
          <Segmented
            size="small"
            options={VIEW_OPTIONS}
            value={activeView}
            onChange={(value) => {
              const next = value as ResultView;
              if (next === "chart") setChartError(null);
              setView(next);
            }}
          />
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            表格
          </Typography.Text>
        )}
        <Typography.Text type="secondary" style={{ fontSize: 12, color: token.colorTextTertiary }}>
          {`共 ${data.rows.length} 行`}
          {data.truncated ? " · 已截断" : ""}
        </Typography.Text>
      </div>

      {chartError ? (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="图表渲染失败，已切换为表格展示"
          description={chartError}
        />
      ) : null}

      {activeView === "chart" && chartOption ? (
        <EChart option={chartOption} onError={handleChartError} />
      ) : (
        <ResultTable data={data} />
      )}
    </div>
  );
}
