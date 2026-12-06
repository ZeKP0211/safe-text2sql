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

/** 后端未连接时的兜底示例问题，不绑定 Mock 场景。 */
export const FALLBACK_EXAMPLES: ExampleItem[] = [
  {
    key: "fallback-employees",
    label: "部门员工",
    question: "列出研发部所有员工的姓名、职位和入职日期",
    scenario: null,
  },
  {
    key: "fallback-sales",
    label: "部门销售额",
    question: "统计各部门的销售总额",
    scenario: null,
  },
  {
    key: "fallback-top-salary",
    label: "高薪员工",
    question: "查询工资最高的前 5 名员工",
    scenario: null,
  },
];
