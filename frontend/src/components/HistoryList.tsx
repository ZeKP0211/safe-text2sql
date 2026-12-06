import { Button, Empty, List, Space, Tag, Tooltip, Typography } from "antd";
import type { HistoryRow, HistoryStatus } from "../types/ui";

const STATUS_META: Record<HistoryStatus, { color: string; label: string }> = {
  success: { color: "green", label: "成功" },
  blocked: { color: "red", label: "已拦截" },
  failed: { color: "orange", label: "失败" },
  request_failed: { color: "volcano", label: "请求失败" },
};

interface HistoryListProps {
  rows: HistoryRow[];
  /** 服务端历史是否可用；false 时列表来自本次会话内存。 */
  persisted: boolean;
  /** 当前正在回看的记录 id。 */
  viewingId: string | null;
  onView: (row: HistoryRow) => void;
  onRerun: (row: HistoryRow) => void;
}

/** 查询历史列表：可回看快照（服务端记录）或重新执行（任意记录）。 */
export function HistoryList({
  rows,
  persisted,
  viewingId,
  onView,
  onRerun,
}: HistoryListProps) {
  if (rows.length === 0) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description={persisted ? "暂无持久化历史" : "本次会话暂无查询记录"}
      />
    );
  }

  return (
    <List
      size="small"
      dataSource={rows}
      renderItem={(row) => (
        <List.Item
          actions={[
            <Tooltip
              key="view"
              title={
                row.canView
                  ? "回看当时的结果，不重新执行"
                  : "本次会话记录不含响应体，只能重新执行"
              }
            >
              <Button
                size="small"
                type="link"
                disabled={!row.canView}
                onClick={() => onView(row)}
              >
                查看结果
              </Button>
            </Tooltip>,
            <Button key="rerun" size="small" type="link" onClick={() => onRerun(row)}>
              重新执行
            </Button>,
          ]}
        >
          <Space direction="vertical" size={2} style={{ width: "100%" }}>
            <Typography.Text ellipsis style={{ maxWidth: "100%" }}>
              {row.question}
            </Typography.Text>
            <Space size={[8, 0]} wrap>
              <Tag color={STATUS_META[row.status].color}>{STATUS_META[row.status].label}</Tag>
              {viewingId === row.id ? <Tag color="blue">查看中</Tag> : null}
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {new Date(row.at).toLocaleString("zh-CN", { hour12: false })}
              </Typography.Text>
            </Space>
          </Space>
        </List.Item>
      )}
    />
  );
}
