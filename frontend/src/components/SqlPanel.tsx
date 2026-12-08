import { useMemo } from "react";
import { App as AntdApp, Button, theme, Tooltip, Typography } from "antd";
import { copyText } from "../lib/clipboard";
import { IconCopy } from "./icons";
import { tokenizeSql } from "../lib/sqlTokens";
import type { SqlTokenKind } from "../lib/sqlTokens";
import type { CSSProperties } from "react";

type SqlTone = "default" | "danger";

interface SqlPanelProps {
  sql: string;
  /** 被安全拦截或失败的 SQL 用红色调提示。 */
  tone?: SqlTone;
  /** 标题文案，缺省按 tone 推导。 */
  title?: string;
}

/** 只读 SQL 展示：仅做文本分词着色，不使用 innerHTML；附带一键复制。 */
export function SqlPanel({ sql, tone = "default", title }: SqlPanelProps) {
  const { token } = theme.useToken();
  const { message } = AntdApp.useApp();
  const tokens = useMemo(() => tokenizeSql(sql), [sql]);

  const kindStyles: Record<SqlTokenKind, CSSProperties> = {
    keyword: { color: token.colorPrimary, fontWeight: 600 },
    string: { color: token.colorSuccess },
    number: { color: token.colorWarningText },
    comment: { color: token.colorTextTertiary, fontStyle: "italic" },
    plain: {},
  };

  const isDanger = tone === "danger";

  const handleCopy = () => {
    void copyText(sql).then((succeeded) => {
      if (succeeded) message.success("SQL 已复制");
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
          {title ?? (isDanger ? "被拦截的 SQL" : "执行的 SQL")}
        </Typography.Text>
        <Tooltip title="复制 SQL">
          <Button
            size="small"
            type="text"
            icon={<IconCopy size={13} />}
            onClick={handleCopy}
            aria-label="复制 SQL"
          />
        </Tooltip>
      </div>

      <pre
        style={{
          margin: 0,
          padding: "12px 14px",
          borderRadius: token.borderRadius,
          background: isDanger ? token.colorErrorBg : token.colorFillQuaternary,
          border: `1px solid ${isDanger ? token.colorErrorBorder : token.colorBorderSecondary}`,
          fontFamily: token.fontFamilyCode,
          fontSize: 13,
          lineHeight: 1.65,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
          overflowX: "auto",
        }}
      >
        {tokens.map((sqlToken, index) =>
          sqlToken.kind === "plain" ? (
            sqlToken.text
          ) : (
            <span key={index} style={kindStyles[sqlToken.kind]}>
              {sqlToken.text}
            </span>
          )
        )}
      </pre>
    </div>
  );
}
