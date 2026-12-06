import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Input,
  Layout,
  Space,
  Tag,
  Typography,
} from "antd";
import { executeQuery, fetchHealth, fetchMockScenarios } from "./api/client";
import type {
  HealthResponse,
  MockScenarioName,
  QueryResponse,
} from "./types/api";

const { Header, Content } = Layout;
const { Title, Text } = Typography;

export function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [scenarios, setScenarios] = useState<Partial<Record<MockScenarioName, string>>>({});
  const [question, setQuestion] = useState("列出研发部所有员工的姓名、职位和入职日期");
  const [selectedScenario, setSelectedScenario] = useState<MockScenarioName | null>("normal_query");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [response, setResponse] = useState<QueryResponse | null>(null);

  useEffect(() => {
    fetchHealth()
      .then(setHealth)
      .catch((err: unknown) => setError(String(err)));
    fetchMockScenarios()
      .then((res) => setScenarios(res.scenarios))
      .catch(() => {
        /* Mock scenarios are optional when backend is offline */
      });
  }, []);

  const handleSubmit = async () => {
    if (!question.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const res = await executeQuery({
        question: question.trim(),
        dialect: "sqlite",
        max_rows: 100,
        mock_scenario: selectedScenario,
      });
      setResponse(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <Layout style={{ minHeight: "100vh", background: "#f5f7fa" }}>
      <Header
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          background: "#001529",
          paddingInline: 24,
        }}
      >
        <Title level={4} style={{ color: "#fff", margin: 0 }}>
          Safe Text-to-SQL (Phase 0 Skeleton)
        </Title>
        <Space>
          <Tag color={health ? "green" : "default"}>
            {health ? `API OK (${health.use_mock_pipeline ? "MOCK" : "REAL"})` : "API 未连接"}
          </Tag>
        </Space>
      </Header>

      <Content style={{ maxWidth: 960, width: "100%", margin: "24px auto", paddingInline: 16 }}>
        <Space direction="vertical" size="middle" style={{ width: "100%" }}>
          <Card title="Phase 0 Mock 联调验证骨架">
            <Space direction="vertical" size="middle" style={{ width: "100%" }}>
              <Space wrap>
                <Text type="secondary">快捷 Mock 场景：</Text>
                {(Object.entries(scenarios) as Array<[MockScenarioName, string]>).map(
                  ([key, prompt]) => (
                    <Button
                      key={key}
                      size="small"
                      type={selectedScenario === key ? "primary" : "default"}
                      onClick={() => {
                        setSelectedScenario(key);
                        setQuestion(prompt);
                      }}
                    >
                      {key}
                    </Button>
                  )
                )}
              </Space>

              <Input.TextArea
                rows={3}
                value={question}
                onChange={(e) => {
                  setQuestion(e.target.value);
                  setSelectedScenario(null);
                }}
                placeholder="输入自然语言查询问题..."
              />

              <Button type="primary" loading={loading} onClick={handleSubmit}>
                发送到 POST /api/query
              </Button>
            </Space>
          </Card>

          {error && <Alert type="error" showIcon message="请求失败" description={error} />}

          {response && (
            <Card
              title={`响应摘要 (${response.trace_id})`}
              extra={
                <Space>
                  <Tag
                    color={
                      response.status === "success"
                        ? "green"
                        : response.status === "blocked"
                        ? "red"
                        : "orange"
                    }
                  >
                    {response.status.toUpperCase()}
                  </Tag>
                  <Tag>修复次数: {response.repair_count}</Tag>
                  <Tag>Trace 步数: {response.trace.length}</Tag>
                </Space>
              }
            >
              <pre
                style={{
                  margin: 0,
                  maxHeight: 420,
                  overflow: "auto",
                  background: "#f6f8fa",
                  padding: 12,
                  borderRadius: 6,
                  fontSize: 12,
                }}
              >
                {JSON.stringify(response, null, 2)}
              </pre>
            </Card>
          )}
        </Space>
      </Content>
    </Layout>
  );
}

export default App;
