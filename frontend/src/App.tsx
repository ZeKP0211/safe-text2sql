import { useCallback, useState } from "react";
import { Button, Grid, Layout, Popover, Space, Tag, theme, Tooltip } from "antd";
import { IconHelp, IconPanelLeft, IconSparkle } from "./components/icons";
import { useBackendMeta } from "./hooks/useBackendMeta";
import { QueryWorkbench } from "./pages/QueryWorkbench";
import type { QueryMode } from "./types/ui";

const { Header, Content } = Layout;

/** 侧栏折叠状态存 localStorage，刷新后保持用户习惯。 */
const COLLAPSE_KEY = "t2sql.sidebar.collapsed";

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}

const MODE_META: Record<QueryMode, { label: string; color: string }> = {
  mock: { label: "Mock 演示", color: "blue" },
  real: { label: "真实管道", color: "green" },
  offline: { label: "API 未连接", color: "default" },
};

/**
 * 应用外壳：顶栏（品牌、运行模式、模型/数据库徽标、帮助、侧栏开关）+ 工作台。
 *
 * 顶栏高度固定，主体占满剩余视口：左右两栏各自滚动，不再整页滚动，
 * 这样「结果」和「历史」始终各自保持位置。
 */
export function App() {
  const { token } = theme.useToken();
  const screens = Grid.useBreakpoint();
  const { health, scenarios, checking, refresh } = useBackendMeta();
  const [collapsed, setCollapsed] = useState<boolean>(readCollapsed);

  const twoColumn = screens.lg !== false;
  const mode: QueryMode = health === null ? "offline" : health.use_mock_pipeline ? "mock" : "real";
  const modeMeta = MODE_META[mode];

  const toggleSidebar = useCallback(() => {
    setCollapsed((previous) => {
      const next = !previous;
      try {
        window.localStorage.setItem(COLLAPSE_KEY, next ? "1" : "0");
      } catch {
        /* 隐私模式下写入失败，忽略即可 */
      }
      return next;
    });
  }, []);

  const helpContent = (
    <div style={{ maxWidth: 300, fontSize: 12, lineHeight: 1.9 }}>
      <div>· 用一句中文描述要的数据，越具体越好。</div>
      <div>· 状态只有三种：成功 / 已拦截 / 失败，拦截也是正常响应。</div>
      <div>· 「执行管道」按架构顺序展示每步耗时，悬停可看输入输出摘要。</div>
      <div>· 点左侧历史可回看当时结果，不会重新执行。</div>
    </div>
  );

  return (
    <Layout style={{ height: "100vh", overflow: "hidden" }}>
      <Header
        style={{
          display: "flex",
          alignItems: "center",
          gap: 12,
          borderBottom: `1px solid ${token.colorBorderSecondary}`,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <div
            style={{
              width: 30,
              height: 30,
              borderRadius: 9,
              background: `linear-gradient(135deg, ${token.colorPrimary} 0%, ${token.colorInfoActive} 100%)`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <IconSparkle size={17} style={{ color: token.colorTextLightSolid }} />
          </div>
          <div>
            <div style={{ fontSize: 14, fontWeight: 600, lineHeight: 1.25 }}>安全 Text-to-SQL</div>
            <div style={{ fontSize: 11, color: token.colorTextTertiary, lineHeight: 1.25 }}>
              自然语言查询 · 安全校验 · 可解释轨迹
            </div>
          </div>
        </div>

        <div style={{ flex: 1 }} />

        <Space size={8} align="center">
          <Tag color={modeMeta.color} bordered={false}>
            {modeMeta.label}
          </Tag>

          {health && screens.md ? (
            <Space size={4}>
              <Tag bordered={false}>{`LLM ${health.llm_provider}`}</Tag>
              <Tag bordered={false}>{`DB ${health.db_provider}`}</Tag>
            </Space>
          ) : null}

          {mode === "offline" ? (
            <Button size="small" type="link" loading={checking} onClick={refresh}>
              重试连接
            </Button>
          ) : null}

          <Popover placement="bottomRight" title="使用说明" content={helpContent} trigger="click">
            <Button type="text" icon={<IconHelp size={16} />} aria-label="使用说明" />
          </Popover>

          {twoColumn ? (
            <Tooltip title={collapsed ? "展开历史面板" : "收起历史面板"}>
              <Button
                type="text"
                icon={<IconPanelLeft size={16} />}
                onClick={toggleSidebar}
                aria-label="切换历史面板"
              />
            </Tooltip>
          ) : null}
        </Space>
      </Header>

      <Content
        style={{
          flex: 1,
          minHeight: 0,
          display: "flex",
          flexDirection: "column",
          background: token.colorBgLayout,
        }}
      >
        <QueryWorkbench
          scenarios={scenarios}
          mode={mode}
          collapsed={collapsed}
          twoColumn={twoColumn}
        />
      </Content>
    </Layout>
  );
}

export default App;
