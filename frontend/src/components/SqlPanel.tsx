import { Space, theme, Typography } from "antd";

interface SqlPanelProps {
  sql: string;
}

/** 只读 SQL 展示。安全高亮与风险标签由 C22 在此基础上扩展。 */
export function SqlPanel({ sql }: SqlPanelProps) {
  const { token } = theme.useToken();

  return (
    <Space direction="vertical" size={4} style={{ width: "100%" }}>
      <Typography.Text type="secondary">执行 SQL</Typography.Text>
      <pre
        style={{
          margin: 0,
          padding: 12,
          borderRadius: token.borderRadius,
          background: token.colorFillQuaternary,
          fontFamily: "Consolas, Monaco, 'Courier New', monospace",
          fontSize: 13,
          lineHeight: 1.6,
          whiteSpace: "pre-wrap",
          wordBreak: "break-all",
        }}
      >
        {sql}
      </pre>
    </Space>
  );
}
