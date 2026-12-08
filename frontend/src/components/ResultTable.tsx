import { useMemo } from "react";
import { Empty, Table, Typography } from "antd";
import type { TableColumnsType } from "antd";
import type { PresentationResult } from "../types/api";

function renderCell(value: unknown) {
  if (value === null || value === undefined) {
    return (
      <Typography.Text type="secondary" italic>
        NULL
      </Typography.Text>
    );
  }
  if (typeof value === "object") {
    return <Typography.Text code>{JSON.stringify(value)}</Typography.Text>;
  }
  return String(value);
}

interface ResultTableProps {
  data: PresentationResult;
}

/**
 * 结果表格：列序与列名完全取自 `data.columns`，缺值按 NULL 渲染。
 *
 * 全列都是数字的列右对齐并使用等宽数字，金额/计数类结果更容易纵向扫读。
 */
export function ResultTable({ data }: ResultTableProps) {
  const numericColumns = useMemo(() => {
    const numeric = new Set<string>();
    for (const name of data.columns) {
      const sample = data.rows
        .slice(0, 20)
        .map((row) => row[name])
        .filter((value) => value !== null && value !== undefined);
      if (sample.length > 0 && sample.every((value) => typeof value === "number")) {
        numeric.add(name);
      }
    }
    return numeric;
  }, [data]);

  if (data.rows.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的数据" />;
  }

  const columns: TableColumnsType<Record<string, unknown>> = data.columns.map((name) => ({
    title: name,
    dataIndex: name,
    key: name,
    ellipsis: true,
    align: numericColumns.has(name) ? "right" : "left",
    render: (value: unknown) =>
      numericColumns.has(name) ? (
        <span style={{ fontVariantNumeric: "tabular-nums" }}>{renderCell(value)}</span>
      ) : (
        renderCell(value)
      ),
  }));

  return (
    <Table<Record<string, unknown>>
      size="small"
      columns={columns}
      dataSource={data.rows}
      rowKey={(_, index) => String(index ?? 0)}
      pagination={{
        pageSize: 10,
        hideOnSinglePage: true,
        showSizeChanger: false,
        showTotal: (total) => `共 ${total} 行`,
      }}
      scroll={{ x: "max-content" }}
    />
  );
}
