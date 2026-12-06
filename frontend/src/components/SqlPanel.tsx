import { useMemo } from "react";
import type { CSSProperties } from "react";
import { Space, theme, Typography } from "antd";
import { tokenizeSql } from "../lib/sqlTokens";
import type { SqlTokenKind } from "../lib/sqlTokens";

type SqlTone = "default" | "danger";

interface SqlPanelProps {
  sql: string;
  /** 被安全拦截或失败的 SQL 用红色调提示。 */
  tone?: SqlTone;
  /** 标题文案，缺省按 tone 推导。 */
  title?: string;
}

/** 只读 SQL 展示：仅做文本分词着色，不使用 innerHTML。 */
export function SqlPanel({ sql, tone = "default", title }: SqlPanelProps) {
  const { token } = theme.useToken();
  const tokens = useMemo(() => tokenizeSql(sql), [sql]);

  const kindStyles: Record<SqlTokenKind, CSSProperties> = {
    keyword: { color: token.colorPrimary, fontWeight: 600 },
    string: { color: token.colorSuccess },
    number: { color: token.colorWarningText },
    comment: { color: token.colorTextTertiary, fontStyle: "italic" },
    plain: {},
  };

  const isDanger = tone === "danger";

  return (
    <Space direction="vertical" size={4} style={{ width: "100%" }}>
      <Typography.Text type="secondary">
        {title ?? (isDanger ? "被拦截的 SQL" : "执行 SQL")}
      </Typography.Text>
      <pre
        style={{
          margin: 0,
          padding: 12,
          borderRadius: token.borderRadius,
          background: isDanger ? token.colorErrorBg : token.colorFillQuaternary,
          border: `1px solid ${isDanger ? token.colorErrorBorder : "transparent"}`,
          fontFamily: token.fontFamilyCode,
          fontSize: 13,
          lineHeight: 1.6,
          whiteSpace: "pre-wrap",
          wordBreak: "break-all",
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
    </Space>
  );
}
