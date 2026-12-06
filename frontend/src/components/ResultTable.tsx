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

/** 结果表格：列序与列名完全取自 `data.columns`，缺值按 NULL 渲染。 */
export function ResultTable({ data }: ResultTableProps) {
  if (data.rows.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的数据" />;
  }

  const columns: TableColumnsType<Record<string, unknown>> = data.columns.map((name) => ({
    title: name,
    dataIndex: name,
    key: name,
    ellipsis: true,
    render: (value: unknown) => renderCell(value),
  }));

  return (
    <Table<Record<string, unknown>>
      size="small"
      bordered
      columns={columns}
      dataSource={data.rows}
      rowKey={(record) => data.rows.indexOf(record)}
      pagination={{ pageSize: 10, hideOnSinglePage: true }}
      scroll={{ x: "max-content" }}
    />
  );
}
