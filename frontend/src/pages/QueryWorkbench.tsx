import { useMemo, useRef, useState } from "react";
import { App as AntdApp, theme } from "antd";
import { fetchHistoryDetail, fetchUnfilteredPreview } from "../api/client";
import { HistoryPanel } from "../components/HistoryPanel";
import { QueryComposer } from "../components/QueryComposer";
import { ResultSection } from "../components/ResultSection";
import { UnfilteredComparePanel } from "../components/UnfilteredComparePanel";
import { useHistoryFeed } from "../hooks/useHistoryFeed";
import { useQueryHistory } from "../hooks/useQueryHistory";
import { useQueryRunner } from "../hooks/useQueryRunner";
import { FALLBACK_EXAMPLES, SCENARIO_LABELS } from "../lib/exampleQuestions";
import { toHistoryRow, toHistoryRowFromMemory } from "../lib/history";
import { SIDEBAR_WIDTH } from "../theme";
import type { ExampleItem } from "../lib/exampleQuestions";
import type {
  HistoryDetail,
  MockScenarioName,
  ModelTier,
  QueryRequest,
  UnfilteredSqlPreview,
} from "../types/api";
import type { HistoryRow, QueryMode } from "../types/ui";

interface QueryWorkbenchProps {
  scenarios: Record<MockScenarioName, string> | null;
  mode: QueryMode;
  /** 左侧历史面板是否折叠（仅双栏布局生效）。 */
  collapsed: boolean;
  twoColumn: boolean;
}

/** 结果区当前展示的是实时结果还是某条历史快照。 */
type ViewTarget = { kind: "live" } | { kind: "history"; detail: HistoryDetail };

/**
 * 查询工作台：主区是「提问 + 结果」，左侧是查询历史。
 *
 * 提问框放在右侧主区顶部，输入与结果在同一列，视线不用左右横跳；左侧只承担历史这一件事，
 * 因此可以整体折叠，把宽度让给宽表格。
 */
export function QueryWorkbench({ scenarios, mode, collapsed, twoColumn }: QueryWorkbenchProps) {
  const { token } = theme.useToken();
  const { message } = AntdApp.useApp();

  const [question, setQuestion] = useState("");
  const [modelTier, setModelTier] = useState<ModelTier>("auto");
  const [selectedScenario, setSelectedScenario] = useState<MockScenarioName | null>(null);
  const [lastPayload, setLastPayload] = useState<QueryRequest | null>(null);
  const [viewing, setViewing] = useState<ViewTarget>({ kind: "live" });
  const [compareEnabled, setCompareEnabled] = useState(false);
  const [compareLoading, setCompareLoading] = useState(false);
  const [comparePreview, setComparePreview] = useState<UnfilteredSqlPreview | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);
  const compareSeqRef = useRef(0);

  const { loading, response, failure, runId, run } = useQueryRunner();
  const { entries, record, clear: clearMemory } = useQueryHistory();
  const feed = useHistoryFeed();

  const resultBlockRef = useRef<HTMLDivElement | null>(null);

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

  /**
   * 把结果区滚进视口。
   *
   * - 提交查询用 `nearest`：结果就在提问框下方，能不滚就不滚；
   * - 回看历史用 `start`：让快照横幅停在主区顶部，明确「现在看的不是实时结果」。
   */
  const scrollToResult = (align: "start" | "nearest" = "nearest") => {
    resultBlockRef.current?.scrollIntoView({ behavior: "smooth", block: align });
  };

  const runComparePreview = (payload: QueryRequest) => {
    const seq = compareSeqRef.current + 1;
    compareSeqRef.current = seq;
    setCompareLoading(true);
    setCompareError(null);
    setComparePreview(null);
    void fetchUnfilteredPreview(payload)
      .then((res) => {
        if (seq !== compareSeqRef.current) return;
        setComparePreview(res);
      })
      .catch((err: unknown) => {
        if (seq !== compareSeqRef.current) return;
        setCompareError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (seq === compareSeqRef.current) setCompareLoading(false);
      });
  };

  const handleCompareToggle = (checked: boolean) => {
    setCompareEnabled(checked);
    if (checked) {
      setViewing({ kind: "live" });
      if (
        lastPayload !== null &&
        !compareLoading &&
        (comparePreview === null || comparePreview.question !== lastPayload.question)
      ) {
        runComparePreview(lastPayload);
      }
      return;
    }
    if (
      lastPayload !== null &&
      !loading &&
      (response === null || response.question !== lastPayload.question)
    ) {
      void executeSafe(lastPayload);
    }
  };

  const executeSafe = async (payload: QueryRequest) => {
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

  const execute = async (payload: QueryRequest) => {
    setLastPayload(payload);
    setViewing({ kind: "live" });
    scrollToResult("nearest");

    if (compareEnabled) {
      runComparePreview(payload);
      return;
    }

    await executeSafe(payload);
  };

  const handleSubmit = () => {
    const trimmed = question.trim();
    if (!trimmed) return;
    void execute({
      question: trimmed,
      dialect: "sqlite",
      max_rows: 100,
      model_tier: modelTier,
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
        model_tier: modelTier,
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
        setCompareEnabled(false);
        setViewing({ kind: "history", detail });
        scrollToResult("start");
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
      modelTier={modelTier}
      loading={compareEnabled ? compareLoading : loading}
      onModelTierChange={setModelTier}
      compareEnabled={compareEnabled}
      onCompareToggle={handleCompareToggle}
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

  const showUnfilteredOnly = compareEnabled && historical === null;

  /** 提问 + 结果合成一张卡片：按开关在「安全管道」与「无防护原始 SQL」两个窗口间切换。 */
  const workbenchCard = (
    <div
      style={{
        background: token.colorBgContainer,
        border: `1px solid ${token.colorBorderSecondary}`,
        borderRadius: token.borderRadiusLG,
        overflow: "hidden",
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
      <div ref={resultBlockRef} style={{ padding: 20, scrollMarginTop: 16 }}>
        {showUnfilteredOnly ? (
          <UnfilteredComparePanel
            loading={compareLoading}
            preview={comparePreview}
            error={compareError}
          />
        ) : (
          resultSection
        )}
      </div>
    </div>
  );

  if (!twoColumn) {
    return (
      <div style={{ height: "100%", overflowY: "auto" }}>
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
          {workbenchCard}

          <div
            style={{
              background: token.colorBgContainer,
              border: `1px solid ${token.colorBorderSecondary}`,
              borderRadius: token.borderRadiusLG,
              maxHeight: 420,
              overflow: "hidden",
            }}
          >
            {historyPanel}
          </div>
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
        <div style={{ width: SIDEBAR_WIDTH, height: "100%" }}>{historyPanel}</div>
      </aside>

      <main style={{ flex: 1, minWidth: 0, overflowY: "auto", padding: "22px 26px 40px" }}>
        <div style={{ maxWidth: 960, margin: "0 auto" }}>{workbenchCard}</div>
      </main>
    </div>
  );
}
