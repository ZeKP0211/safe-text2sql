import { Layout, Tag, theme, Typography } from "antd";
import { useBackendMeta } from "./hooks/useBackendMeta";
import { QueryWorkbench } from "./pages/QueryWorkbench";

const { Header, Content } = Layout;

export function App() {
  const { token } = theme.useToken();
  const { health, scenarios } = useBackendMeta();

  const modeLabel = health ? (health.use_mock_pipeline ? "Mock 模式" : "真实管道") : "API 未连接";

  return (
    <Layout style={{ minHeight: "100vh", background: token.colorBgLayout }}>
      <Header
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
        }}
      >
        <Typography.Title level={4} style={{ color: token.colorTextLightSolid, margin: 0 }}>
          安全 Text-to-SQL 查询台
        </Typography.Title>
        <Tag color={health ? "green" : "default"}>{modeLabel}</Tag>
      </Header>

      <Content style={{ width: "100%", maxWidth: 1080, margin: "24px auto", paddingInline: 16 }}>
        <QueryWorkbench scenarios={scenarios} />
      </Content>
    </Layout>
  );
}

export default App;
