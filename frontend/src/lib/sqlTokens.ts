/**
 * 极简 SQL 词法切分，只用于前端着色。
 *
 * 只产出文本片段，由 React 以文本节点渲染，不拼接 HTML。
 */

export type SqlTokenKind = "keyword" | "string" | "number" | "comment" | "plain";

export interface SqlToken {
  text: string;
  kind: SqlTokenKind;
}

const KEYWORDS = new Set([
  "SELECT",
  "FROM",
  "WHERE",
  "JOIN",
  "INNER",
  "LEFT",
  "RIGHT",
  "OUTER",
  "FULL",
  "CROSS",
  "ON",
  "AS",
  "GROUP",
  "BY",
  "ORDER",
  "HAVING",
  "LIMIT",
  "OFFSET",
  "ASC",
  "DESC",
  "DISTINCT",
  "AND",
  "OR",
  "NOT",
  "IN",
  "IS",
  "NULL",
  "LIKE",
  "BETWEEN",
  "EXISTS",
  "UNION",
  "ALL",
  "CASE",
  "WHEN",
  "THEN",
  "ELSE",
  "END",
  "WITH",
  "SUM",
  "COUNT",
  "AVG",
  "MIN",
  "MAX",
]);

const TOKEN_PATTERN =
  /(--[^\n]*|\/\*[\s\S]*?\*\/|'(?:[^']|'')*'|"(?:[^"]|"")*"|\b\d+(?:\.\d+)?\b|[A-Za-z_][A-Za-z0-9_]*|\s+|[\s\S])/g;

function classify(text: string): SqlTokenKind {
  if (text.startsWith("--") || text.startsWith("/*")) return "comment";
  if (text.startsWith("'") || text.startsWith('"')) return "string";
  if (/^\d/.test(text)) return "number";
  if (/^[A-Za-z_]/.test(text) && KEYWORDS.has(text.toUpperCase())) return "keyword";
  return "plain";
}

export function tokenizeSql(sql: string): SqlToken[] {
  const tokens: SqlToken[] = [];
  for (const match of sql.matchAll(TOKEN_PATTERN)) {
    tokens.push({ text: match[0], kind: classify(match[0]) });
  }
  return tokens;
}
