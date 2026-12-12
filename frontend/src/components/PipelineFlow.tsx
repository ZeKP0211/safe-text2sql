import { useEffect, useState } from "react";
import { Button, Space, Tag, theme, Typography } from "antd";
import { formatDuration } from "../lib/format";
import {
  STAGE_SHORT,
  STATUS_LABELS,
  repairForAttempt,
  sortEvents,
  traceKey,
} from "../lib/trace";
import { StageDetail } from "./StageDetail";
import type { RepairRecord, StageStatus, TraceEvent } from "../types/api";

interface PipelineFlowProps {
  events: TraceEvent[];
  repairs: RepairRecord[];
  totalMs: number;
  /** 当前展开的阶段键（`step_index-attempt`），null 表示全部收起。 */
  openKey: string | null;
  onOpenChange: (key: string | null) => void;
}

/**
 * 执行管道：横向阶段条 + 点击后在内联区域展开该阶段详情。
 *
 * 用点击而不是 hover：内容长、需要选中复制、且触屏没有 hover。同一时刻只展开一段，
 * 避免六个阶段同时摊开把页面拉成几屏。
 */
export function PipelineFlow({
  events,
  repairs,
  totalMs,
  openKey,
  onOpenChange,
}: PipelineFlowProps) {
  const { token } = theme.useToken();
  const [hoverKey, setHoverKey] = useState<string | null>(null);
  const [showFullChain, setShowFullChain] = useState(false);

  useEffect(() => {
    if (!openKey) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onOpenChange(null);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [openKey, onOpenChange]);

  if (events.length === 0) return null;

  const sorted = sortEvents(events);
  const openEvent = sorted.find((event) => traceKey(event) === openKey) ?? null;
  const openRepair = openEvent ? repairForAttempt(repairs, openEvent.attempt) : null;

  const colorOf = (status: StageStatus) => {
    if (status === "success") return token.colorSuccess;
    if (status === "skipped") return token.colorTextQuaternary;
    return token.colorError;
  };

  return (
    <div id="pipeline-flow">
      <div
        style={{
          display: "flex",
          alignItems: "baseline",
          justifyContent: "space-between",
          marginBottom: 12,
        }}
      >
        <Space size={8} align="baseline">
          <Typography.Text strong>执行管道</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {`${sorted.length} 步 · ${formatDuration(totalMs)}`}
          </Typography.Text>
        </Space>
        <Space size={8} align="center">
          {repairs.length > 0 ? (
            <Tag color="processing" bordered={false}>{`修复 ${repairs.length} 次`}</Tag>
          ) : null}
          <Button size="small" type={showFullChain ? "primary" : "default"} onClick={() => setShowFullChain((value) => !value)}>
            {showFullChain ? "收起全链路" : "全链路检查"}
          </Button>
        </Space>
      </div>

      {showFullChain ? (
        <div
          style={{
            marginBottom: 12,
            padding: "10px 12px",
            borderRadius: token.borderRadius,
            border: `1px solid ${token.colorBorderSecondary}`,
            background: token.colorFillQuaternary,
          }}
        >
          <Typography.Text strong style={{ fontSize: 13 }}>
            全链路检查
          </Typography.Text>
          <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 6 }}>
            {sorted.map((event) => {
              const detail = event.error
                ? `${event.error.code}: ${event.error.message}`
                : event.output_summary || "—";
              return (
                <div
                  key={`full-${traceKey(event)}`}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "92px 56px 64px minmax(0, 1fr)",
                    alignItems: "baseline",
                    gap: 8,
                    fontSize: 11,
                  }}
                >
                  <span style={{ fontWeight: 600 }}>
                    {STAGE_SHORT[event.stage] ?? event.stage}
                    {event.attempt > 0 ? ` #${event.attempt}` : ""}
                  </span>
                  <Tag
                    color={event.status === "success" ? "success" : event.status === "skipped" ? "default" : "error"}
                    bordered={false}
                    style={{ margin: 0 }}
                  >
                    {STATUS_LABELS[event.status]}
                  </Tag>
                  <span style={{ color: token.colorTextTertiary }}>{formatDuration(event.duration_ms)}</span>
                  <span
                    style={{
                      color: event.error ? token.colorError : token.colorTextSecondary,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                    title={detail}
                  >
                    {detail}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}

      <div style={{ display: "flex", gap: 8, overflowX: "auto", paddingBottom: 4 }}>
        {sorted.map((event) => {
          const key = traceKey(event);
          const open = key === openKey;
          const retried = event.attempt > 0;

          return (
            <button
              key={key}
              type="button"
              aria-expanded={open}
              aria-controls="pipeline-stage-detail"
              onClick={() => onOpenChange(open ? null : key)}
              onMouseEnter={() => setHoverKey(key)}
              onMouseLeave={() => setHoverKey(null)}
              style={{
                flex: "1 0 92px",
                minWidth: 92,
                textAlign: "left",
                padding: "8px 8px 10px",
                border: "none",
                borderRadius: token.borderRadiusSM,
                background: open
                  ? token.colorFillSecondary
                  : hoverKey === key
                    ? token.colorFillQuaternary
                    : "transparent",
                cursor: "pointer",
                font: "inherit",
                color: "inherit",
                transition: "background .12s ease",
              }}
            >
              <div
                style={{
                  height: 3,
                  borderRadius: 2,
                  background: retried ? token.colorInfo : colorOf(event.status),
                  opacity: event.status === "skipped" ? 0.35 : 1,
                }}
              />
              <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 4 }}>
                <span
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {STAGE_SHORT[event.stage] ?? event.stage}
                </span>
                {retried ? (
                  <span style={{ fontSize: 10, color: token.colorInfo }}>{`#${event.attempt}`}</span>
                ) : null}
              </div>
              <div style={{ fontSize: 11, color: token.colorTextTertiary, marginTop: 2 }}>
                {formatDuration(event.duration_ms)}
              </div>
            </button>
          );
        })}
      </div>

      {openEvent ? (
        <div
          id="pipeline-stage-detail"
          style={{
            marginTop: 12,
            paddingTop: 14,
            borderTop: `1px dashed ${token.colorBorderSecondary}`,
          }}
        >
          <StageDetail event={openEvent} repair={openRepair} />
        </div>
      ) : (
        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
          点击阶段查看详情
        </Typography.Text>
      )}
    </div>
  );
}
