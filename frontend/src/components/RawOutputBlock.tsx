import { App as AntdApp, Button, theme, Tooltip, Typography } from "antd";
import { copyText } from "../lib/clipboard";
import { formatCount, formatDuration } from "../lib/format";
import { expectsModelCall, readLlmMeta } from "../lib/trace";
import { IconCopy } from "./icons";
import type { TraceEvent } from "../types/api";

interface RawOutputBlockProps {
  event: TraceEvent;
}

/**
 * 模型原始返回（`trace[].metadata.raw_output`）。
 *
 * 原文一律按文本节点渲染，不做 markdown 解析、不拼 HTML：内容来自模型，不可信。
 * 三种状态分开表达，避免统一写「暂无」造成误解：采集到（含空内容）/ 该采集但没采到 / 本阶段不调模型。
 */
export function RawOutputBlock({ event }: RawOutputBlockProps) {
  const { token } = theme.useToken();
  const { message } = AntdApp.useApp();
  const meta = readLlmMeta(event);
  const raw = meta.rawOutput;
  const isEmpty = meta.hasRawOutput && (raw ?? "").trim().length === 0;
  const canCopy = meta.hasRawOutput && !isEmpty;

  const metaParts: string[] = [];
  if (meta.provider) metaParts.push(meta.provider);
  if (meta.model) metaParts.push(meta.model);
  if (meta.tokens !== undefined) metaParts.push(`${formatCount(meta.tokens)} tokens`);
  if (meta.latencyMs !== undefined) metaParts.push(formatDuration(meta.latencyMs));
  if (meta.promptVersion) metaParts.push(`提示词 ${meta.promptVersion}`);

  const handleCopy = () => {
    if (!raw) return;
    void copyText(raw).then((succeeded) => {
      if (succeeded) message.success("模型原文已复制");
      else message.error("复制失败，请手动选择文本");
    });
  };

  return (
    <div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          marginBottom: 6,
        }}
      >
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          模型返回
        </Typography.Text>
        {canCopy ? (
          <Tooltip title="复制模型原文">
            <Button
              size="small"
              type="text"
              icon={<IconCopy size={13} />}
              onClick={handleCopy}
              aria-label="复制模型原文"
            />
          </Tooltip>
        ) : null}
      </div>

      {meta.hasRawOutput ? (
        <pre
          style={{
            margin: 0,
            maxHeight: 240,
            overflow: "auto",
            padding: "12px 14px",
            borderRadius: token.borderRadius,
            background: token.colorFillQuaternary,
            border: `1px solid ${token.colorBorderSecondary}`,
            color: isEmpty ? token.colorTextTertiary : token.colorText,
            fontFamily: token.fontFamilyCode,
            fontSize: 12.5,
            lineHeight: 1.65,
            whiteSpace: "pre-wrap",
            wordBreak: "break-word",
          }}
        >
          {isEmpty ? "（模型返回了空内容）" : raw}
        </pre>
      ) : (
        <div
          style={{
            padding: "12px 14px",
            borderRadius: token.borderRadius,
            border: `1px dashed ${token.colorBorderSecondary}`,
            color: token.colorTextTertiary,
            fontSize: 12,
          }}
        >
          {expectsModelCall(event.stage) ? (
            <>
              本次未采集模型原文
              <div style={{ marginTop: 2, fontSize: 11 }}>
                需要后端在 trace[].metadata.raw_output 返回
              </div>
            </>
          ) : (
            "该阶段不调用模型"
          )}
        </div>
      )}

      {metaParts.length > 0 ? (
        <div
          style={{
            marginTop: 6,
            fontSize: 11,
            color: token.colorTextTertiary,
            fontVariantNumeric: "tabular-nums",
          }}
        >
          {metaParts.join(" · ")}
        </div>
      ) : null}
    </div>
  );
}
