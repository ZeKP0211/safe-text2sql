import { useState } from "react";
import { Badge, Button, Empty, Popconfirm, Tag, theme, Tooltip, Typography } from "antd";
import { formatCount, formatDuration, formatTime } from "../lib/format";
import { IconRefresh, IconTrash } from "./icons";
import type { HistoryRow, HistoryStatus } from "../types/ui";

type BadgeStatus = "success" | "processing" | "default" | "error" | "warning";

const STATUS_META: Record<HistoryStatus, { badge: BadgeStatus; label: string }> = {
  success: { badge: "success", label: "成功" },
  blocked: { badge: "error", label: "已拦截" },
  failed: { badge: "warning", label: "失败" },
  request_failed: { badge: "warning", label: "请求失败" },
};

interface HistoryPanelProps {
  rows: HistoryRow[];
  /** 服务端历史是否可用；false 时列表来自本次会话内存。 */
  persisted: boolean;
  /** 首屏列表是否仍在加载。 */
  loading: boolean;
  /** 当前正在回看的记录 id。 */
  viewingId: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  onView: (row: HistoryRow) => void;
  onRerun: (row: HistoryRow) => void;
  onClear: () => void;
  onLoadMore: () => void;
}

/**
 * 查询历史面板。
 *
 * 一行同时给出「当时发生了什么」：状态、行数、耗时、修复次数——这些都来自服务端摘要，
 * 内存记录没有就留空，不做估算。点击行 = 优先回看快照，没有快照则重新执行。
 */
export function HistoryPanel({
  rows,
  persisted,
  loading,
  viewingId,
  hasMore,
  loadingMore,
  onView,
  onRerun,
  onClear,
  onLoadMore,
}: HistoryPanelProps) {
  const { token } = theme.useToken();
  const [hovered, setHovered] = useState<string | null>(null);

  return (
    <div style={{ display: "flex", flexDirection: "column", minHeight: 0, height: "100%" }}>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "14px 18px 8px",
        }}
      >
        <div>
          <Typography.Text strong>最近查询</Typography.Text>
          <div style={{ fontSize: 11, color: token.colorTextTertiary, marginTop: 2 }}>
            {persisted ? "服务端已保存，可回看当时结果" : "仅本次会话，刷新后丢失"}
          </div>
        </div>
        <Popconfirm
          title="清空查询历史？"
          description={persisted ? "服务端记录与本次会话记录都会清除，不可恢复。" : "本次会话记录会清除，不可恢复。"}
          okText="清空"
          cancelText="取消"
          okButtonProps={{ danger: true }}
          onConfirm={onClear}
        >
          <Tooltip title="清空历史">
            <Button
              size="small"
              type="text"
              disabled={rows.length === 0}
              icon={<IconTrash size={14} />}
              aria-label="清空查询历史"
            />
          </Tooltip>
        </Popconfirm>
      </div>

      <div style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: "0 10px 12px" }}>
        {rows.length === 0 ? (
          <div style={{ padding: "32px 8px" }}>
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={
                <span style={{ fontSize: 12, color: token.colorTextTertiary }}>
                  {loading ? "加载中…" : "还没有查询记录"}
                </span>
              }
            />
          </div>
        ) : (
          rows.map((row) => {
            const meta = STATUS_META[row.status];
            const selected = viewingId === row.id;
            const active = hovered === row.id || selected;

            const facts: string[] = [meta.label];
            if (row.rowCount !== null) facts.push(`${formatCount(row.rowCount)} 行`);
            if (row.durationMs !== null) facts.push(formatDuration(row.durationMs));
            if (row.repairCount !== null && row.repairCount > 0) {
              facts.push(`修复 ${row.repairCount} 次`);
            }
            const parts = [formatTime(row.at), ...facts];

            return (
              <div
                key={row.id}
                onMouseEnter={() => setHovered(row.id)}
                onMouseLeave={() => setHovered(null)}
                onClick={() => (row.canView ? onView(row) : onRerun(row))}
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  gap: 8,
                  padding: "9px 8px",
                  borderRadius: token.borderRadiusSM,
                  cursor: "pointer",
                  background: selected
                    ? token.colorPrimaryBg
                    : hovered === row.id
                      ? token.colorFillQuaternary
                      : "transparent",
                  boxShadow: selected ? `inset 2px 0 0 ${token.colorPrimary}` : undefined,
                  transition: "background .12s ease",
                }}
              >
                <Badge status={meta.badge} style={{ marginTop: 5 }} />

                <div style={{ flex: 1, minWidth: 0 }}>
                  <div
                    style={{
                      fontSize: 13,
                      lineHeight: 1.45,
                      color: token.colorText,
                      display: "-webkit-box",
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: "vertical",
                      overflow: "hidden",
                    }}
                  >
                    {row.question}
                  </div>

                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      flexWrap: "wrap",
                      gap: 5,
                      marginTop: 4,
                      fontSize: 11,
                      color: token.colorTextTertiary,
                    }}
                  >
                    <span>
                      {parts.map((part, index) => (
                        <span key={`${part}-${index}`}>
                          {index > 0 ? (
                            <span style={{ color: token.colorTextQuaternary, margin: "0 4px" }}>·</span>
                          ) : null}
                          <span style={part.startsWith("修复") ? { color: token.colorInfo } : undefined}>
                            {part}
                          </span>
                        </span>
                      ))}
                    </span>
                    {selected ? (
                      <Tag color="blue" bordered={false} style={{ marginInlineStart: 2 }}>
                        查看中
                      </Tag>
                    ) : null}
                  </div>
                </div>

                <div
                  onClick={(event) => event.stopPropagation()}
                  style={{
                    display: "flex",
                    gap: 2,
                    opacity: active ? 1 : 0.35,
                    transition: "opacity .12s ease",
                  }}
                >
                  <Tooltip title="按原问题重新执行">
                    <Button
                      size="small"
                      type="text"
                      icon={<IconRefresh size={13} />}
                      aria-label="重新执行"
                      onClick={() => onRerun(row)}
                    />
                  </Tooltip>
                </div>
              </div>
            );
          })
        )}

        {hasMore ? (
          <Button
            block
            size="small"
            type="text"
            loading={loadingMore}
            onClick={onLoadMore}
            style={{ marginTop: 4 }}
          >
            加载更早的记录
          </Button>
        ) : null}
      </div>
    </div>
  );
}
