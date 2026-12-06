import type { ThemeConfig } from "antd";

/**
 * 全站设计令牌：品牌色、语义色、圆角与字体只在此处定义。
 *
 * 组件一律通过 antd token 取值，不散落色值（AGENTS §7）。改配色只改这一个文件。
 */
export const appTheme: ThemeConfig = {
  token: {
    colorPrimary: "#2f6feb",
    colorInfo: "#2f6feb",
    colorSuccess: "#16a34a",
    colorWarning: "#d97706",
    colorError: "#dc2626",
    colorTextBase: "#1f2430",
    colorBgLayout: "#f6f7f9",
    colorBgContainer: "#ffffff",
    colorBorder: "#e3e7ee",
    colorBorderSecondary: "#eef0f3",
    borderRadius: 10,
    borderRadiusLG: 12,
    borderRadiusSM: 6,
    controlHeight: 36,
    fontSize: 14,
    fontFamily:
      '"Inter", system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
    fontFamilyCode: '"JetBrains Mono", "Cascadia Code", Consolas, "Courier New", monospace',
  },
  components: {
    Layout: {
      headerBg: "#ffffff",
      headerHeight: 56,
      headerPadding: "0 20px",
      bodyBg: "#f6f7f9",
    },
    Card: { paddingLG: 20 },
    Button: {
      fontWeight: 500,
      primaryShadow: "none",
      defaultShadow: "none",
      dangerShadow: "none",
    },
    Table: {
      headerBg: "#fafbfc",
      headerColor: "#5b6472",
      borderColor: "#eef0f3",
    },
    Tag: { defaultBg: "#f3f5f8" },
    Segmented: { itemSelectedBg: "#ffffff", trackBg: "#f0f2f5" },
  },
};

/** 左侧历史面板展开时的宽度（px）。 */
export const SIDEBAR_WIDTH = 360;

/** 顶栏高度（px），与 Layout token 保持一致。 */
export const HEADER_HEIGHT = 56;
