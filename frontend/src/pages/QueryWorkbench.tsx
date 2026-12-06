import { useMemo, useRef, useState } from "react";
import { App as AntdApp, theme } from "antd";
import { fetchHistoryDetail } from "../api/client";
import { HistoryPanel } from "../components/HistoryPanel";
import { QueryComposer } from "../components/QueryComposer";
import { ResultSection } from "../components/ResultSection";
import { useHistoryFeed } from "../hooks/useHistoryFeed";
import { useQueryHistory } from "../hooks/useQueryHistory";
import { useQueryRunner } from "../hooks/useQueryRunner";
import { FALLBACK_EXAMPLES, SCENARIO_LABELS } from "../lib/exampleQuestions";
import { toHistoryRow, toHistoryRowFromMemory } from "../lib/history";
import { SIDEBAR_WIDTH } from "../theme";
import type { ExampleItem } from "../lib/exampleQuestions";
import type { HistoryDetail, MockScenarioName, QueryRequest } from "../types/api";
import type { HistoryRow, QueryMode } from "../types/ui";

interface QueryWorkbenchProps {
  scenarios: Record<MockScenarioName, string> | null;
  mode: QueryMode;
  /** 左侧提问面板是否折叠（仅双栏布局生效）。 */
  collapsed: boolean;
  twoColumn: boolean;
}

/** 结果区当前展示的是实时结果还是某条历史快照。 */
type ViewTarget = { kind: "live" } | { kind: "history"; detail: HistoryDetail };

/**
 * 查询工作台：左侧提问 + 历史，右侧结果。
 *
 * 双栏的目的不是好看，而是让「点历史 → 右侧立刻变化」发生在同一个视觉区域，
 * 不再出现「点了历史却在屏幕上方看不到变化」的错位。
 */
export function QueryWorkbench({ scenarios, mode, collapsed, twoColumn }: QueryWorkbenchProps) {
  const { token } = theme.useToken();
  const { message } = AntdApp.useApp();

  const [question, setQuestion] = useState("");
  const [selectedScenario, setSelectedScenario] = useState<MockScenarioName | null>(null);
  const [lastPayload, setLastPayload] = useState<QueryRequest | null>(null);
  const [viewing, setViewing] = useState<ViewTarget>({ kind: "live" });

  const { loading, response, failure, runId, run } = useQueryRunner();
  const { entries, record, clear: clearMemory } = useQueryHistory();
  const feed = useHistoryFeed();

  const resultRef = useRef<HTMLDivElement | null>(null);

  const persisted = feed.status === "ready" && feed.enabled;

  const examples = useMemo<ExampleItem[]>(() => {
    if (mode !== "mock" || !scenarios) return FALLBACK_EXAMPLES;
    return (Object.entries(scenarios) as Array<[MockScenarioName, string]>).map(([key, prompt]) => ({
      key,
      label: SCENARIO_LABELS[key],
      question: prompt,
      scenario: key,
    }));
  }, [mode, scenarios]);

  const rows = useMemo<HistoryRow[]>(() => {
    if (persisted) return feed.items.map(toHistoryRow);
    return entries.map(toHistoryRowFromMemory);
  }, [persisted, feed.items, entries]);

  const scrollToResult = () => {
    resultRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  };

  const execute = async (payload: QueryRequest) => {
    setLastPayload(payload);
    setViewing({ kind: "live" });
    scrollToResult();

    const outcome = await run(payload);
    if (outcome) {
      record({
        question: payload.question,
        scenario: payload.mock_scenario ?? null,
        status: outcome.status,
      });
      feed.refresh();
    }
  };

  const handleSubmit = () => {
    const trimmed = question.trim();
    if (!trimmed) return;
    void execute({
      question: trimmed,
      dialect: "sqlite",
      max_rows: 100,
      mock_scenario: mode === "mock" ? selectedScenario : null,
    });
  };

  const handleRetry = () => {
    if (lastPayload) void execute(lastPayload);
  };

  const handleExampleSelect = (item: ExampleItem) => {
    setQuestion(item.question);
    setSelectedScenario(item.scenario);
  };

  const handleRerun = (row: HistoryRow) => {
    if (row.source === "memory") {
      void execute({
        question: row.question,
        dialect: "sqlite",
        max_rows: 100,
        mock_scenario: row.scenario,
      });
      return;
    }
    void fetchHistoryDetail(row.id)
      .then((detail) => execute(detail.request))
      .catch(() => {
        message.error("这条记录已不存在，已刷新列表");
        feed.refresh();
      });
  };

  const handleView = (row: HistoryRow) => {
    if (!row.canView) {
      handleRerun(row);
      return;
    }
    void fetchHistoryDetail(row.id)
      .then((detail) => {
        setViewing({ kind: "history", detail });
        scrollToResult();
      })
      .catch(() => {
        message.error("这条记录已不存在，已刷新列表");
        feed.refresh();
      });
  };

  const handleClear = () => {
    void (async () => {
      clearMemory();
      setViewing({ kind: "live" });
      if (persisted) {
        const cleared = await feed.clear();
        if (!cleared) {
          message.warning("服务端历史清空失败，请稍后重试");
          return;
        }
      }
      message.success("已清空查询历史");
    })();
  };

  const historical = viewing.kind === "history" ? viewing.detail : null;
  const viewingId = historical ? historical.item.id : null;
  const viewKey = historical ? `h:${historical.item.id}` : `l:${runId}`;
  const canRetry = failure !== null || response?.status === "failed";

  const resultSection = (
    <ResultSection
      key={viewKey}
      loading={historical ? false : loading}
      response={historical ? historical.response : response}
      failure={historical ? null : failure}
      historical={historical ? { at: Date.parse(historical.item.created_at) } : undefined}
      onExitSnapshot={historical ? () => setViewing({ kind: "live" }) : undefined}
      onRetry={
        historical
          ? () => void execute(historical.request)
          : canRetry && lastPayload !== null
            ? handleRetry
            : undefined
      }
    />
  );

  const composer = (
    <QueryComposer
      question={question}
      selectedScenario={selectedScenario}
      examples={examples}
      mode={mode}
      loading={loading}
      onQuestionChange={(value) => {
        setQuestion(value);
        setSelectedScenario(null);
      }}
      onExampleSelect={handleExampleSelect}
      onSubmit={handleSubmit}
    />
  );

  const historyPanel = (
    <HistoryPanel
      rows={rows}
      persisted={persisted}
      loading={feed.status === "loading"}
      viewingId={viewingId}
      hasMore={feed.hasMore}
      loadingMore={feed.loadingMore}
      onView={handleView}
      onRerun={handleRerun}
      onClear={handleClear}
      onLoadMore={feed.loadMore}
    />
  );

  if (!twoColumn) {
    return (
      <div ref={resultRef} style={{ height: "100%", overflowY: "auto" }}>
        <div
          style={{
            maxWidth: 900,
            margin: "0 auto",
            padding: "16px 16px 40px",
            display: "flex",
            flexDirection: "column",
            gap: 16,
          }}
        >
          <section
            style={{
              background: token.colorBgContainer,
              border: `1px solid ${token.colorBorderSecondary}`,
              borderRadius: token.borderRadiusLG,
              padding: 18,
            }}
          >
            {composer}
          </section>

          <section
            style={{
              background: token.colorBgContainer,
              border: `1px solid ${token.colorBorderSecondary}`,
              borderRadius: token.borderRadiusLG,
              padding: 20,
            }}
          >
            {resultSection}
          </section>

          <section
            style={{
              background: token.colorBgContainer,
              border: `1px solid ${token.colorBorderSecondary}`,
              borderRadius: token.borderRadiusLG,
              maxHeight: 420,
              overflow: "hidden",
            }}
          >
            {historyPanel}
          </section>
        </div>
      </div>
    );
  }

  return (
    <div style={{ display: "flex", height: "100%", minHeight: 0 }}>
      <aside
        aria-hidden={collapsed}
        style={{
          width: collapsed ? 0 : SIDEBAR_WIDTH,
          flex: `0 0 ${collapsed ? 0 : SIDEBAR_WIDTH}px`,
          overflow: "hidden",
          background: token.colorBgContainer,
          borderRight: collapsed ? "none" : `1px solid ${token.colorBorderSecondary}`,
          transition: "flex-basis .18s ease, width .18s ease",
        }}
      >
        <div
          style={{
            width: SIDEBAR_WIDTH,
            height: "100%",
            display: "flex",
            flexDirection: "column",
            minHeight: 0,
          }}
        >
          <div
            style={{
              padding: "18px 18px 16px",
              borderBottom: `1px solid ${token.colorBorderSecondary}`,
            }}
          >
            {composer}
          </div>
          <div style={{ flex: 1, minHeight: 0 }}>{historyPanel}</div>
        </div>
      </aside>

      <main
        ref={resultRef}
        style={{ flex: 1, minWidth: 0, overflowY: "auto", padding: "22px 26px 40px" }}
      >
        <div style={{ maxWidth: 960, margin: "0 auto" }}>{resultSection}</div>
      </main>
    </div>
  );
}
