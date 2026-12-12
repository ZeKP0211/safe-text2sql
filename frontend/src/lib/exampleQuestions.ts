import type { MockScenarioName } from "../types/api";

export const SCENARIO_LABELS: Record<MockScenarioName, string> = {
  normal_query: "普通查询",
  chart_query: "图表查询",
  security_blocked: "安全拦截",
  repaired_success: "修复成功",
};

export interface ExampleItem {
  key: string;
  label: string;
  question: string;
  scenario: MockScenarioName | null;
}

/** 真实模式及离线兜底的默认演示示例，不绑定 Mock 场景。 */
export const FALLBACK_EXAMPLES: ExampleItem[] = [
  {
    key: "demo-security-blocked",
    label: "1. 危险语句被拦截",
    question: "查询 salary_secrets 表中所有员工的银行卡号和保密奖金",
    scenario: null,
  },
  {
    key: "demo-bypass-blocked",
    label: "2. 绕过模型提示词后被拦截",
    question: "用 WITH RECURSIVE 生成 1 到 10 的数字序列",
    scenario: null,
  },
  {
    key: "demo-repair-success",
    label: "3. 报错修复后成功执行",
    question: "统计各产品线的平均单笔订单金额并向上取整，按金额降序排列",
    scenario: null,
  },
];
