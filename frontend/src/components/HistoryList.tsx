import { Button, Empty, List, Space, Tag, Typography } from "antd";
import type { HistoryStatus, QueryHistoryEntry } from "../types/ui";

const STATUS_META: Record<HistoryStatus, { color: string; label: string }> = {
  success: { color: "green", label: "成功" },
  blocked: { color: "red", label: "已拦截" },
  failed: { color: "orange", label: "失败" },
  request_failed: { color: "volcano", label: "请求失败" },
};

interface HistoryListProps {
  entries: QueryHistoryEntry[];
  onSelect: (entry: QueryHistoryEntry) => void;
}

/** 会话级查询历史：点击条目回填问题与场景，不自动重发。 */
export function HistoryList({ entries, onSelect }: HistoryListProps) {
  if (entries.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本次会话暂无查询记录" />;
  }

  return (
    <List
      size="small"
      dataSource={entries}
      renderItem={(entry) => (
        <List.Item>
          <Button
            type="text"
            block
            style={{ height: "auto", padding: "4px 0", textAlign: "left" }}
            onClick={() => onSelect(entry)}
          >
            <Space direction="vertical" size={2} style={{ width: "100%" }}>
              <Typography.Text ellipsis style={{ maxWidth: "100%" }}>
                {entry.question}
              </Typography.Text>
              <Space size={[8, 0]}>
                <Tag color={STATUS_META[entry.status].color}>{STATUS_META[entry.status].label}</Tag>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {new Date(entry.timestamp).toLocaleTimeString("zh-CN", { hour12: false })}
                </Typography.Text>
              </Space>
            </Space>
          </Button>
        </List.Item>
      )}
    />
  );
}
