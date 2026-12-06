# C20 ResultPresenter 实施清单

> 状态：**未实施**。本目录归 C 前端；`backend/` 改动按 AGENTS §2 归 C 后端，或由负责人明确授权后再实施。
> 本清单的目标是让实施者不需要再做设计决策。

依据：《分工计划》C20 行、[models.py](../../backend/contracts/models.py)、[interfaces.py](../../backend/contracts/interfaces.py)、[test_architecture.py](../../backend/tests/test_architecture.py)。

## 1. 位置与接口

| 项 | 内容 |
|---|---|
| 实现 | `backend/stages/presenter.py`（新建） |
| 测试 | `backend/tests/test_presenter_and_ext.py`（与 C31/C32 共用，按分工表） |
| 基类 | `BaseStage`，`name -> StageName.RESULT_PRESENTER` |
| 签名 | `run(context: QueryContext) -> StageResult` |
| 输入 | `context.execution_result: ExecutionResult`（空表示上游失败，直接返回 failed） |
| 输出 | `context.presentation: PresentationResult`；`StageResult(stage=RESULT_PRESENTER, status=SUCCESS, output_summary="推荐展示：bar")` |

**边界约束**（架构守护测试拦截，实施时不要踩）：

- 只能 import `backend.contracts` 与标准库；
- 禁止 import 其他 `backend.stages.*` 模块（[test_architecture.py](../../backend/tests/test_architecture.py#L124-L137)）；
- 禁止 import `backend.adapters.*` 或具体驱动。

## 2. 数据映射（ExecutionResult → PresentationResult）

| 源字段 | 目标字段 | 规则 |
|---|---|---|
| `columns` | `columns` | 保持原顺序，不改名、不转小写 |
| `column_types` | `column_types` | 原样透传（SQLite 下为 `TEXT/INTEGER/REAL/BLOB`） |
| `rows` | `rows` | 每行只保留 `columns` 中的键；缺键补 `None`；不要新增 `__row_key` 之类的内部键 |
| `row_count` | `row_count` | 与 `len(rows)` 语义需一致：若执行器在截断后仍返回总数，C24 会暴露给前端（前端 Tag 按 `row_count` 显示） |
| `truncated` | `truncated` | 原样透传 |
| — | `recommended_chart` | 见第 3 节 |
| — | `chart_config` | 见第 4 节 |

`ExecutionResult.risk_warnings` 由编排器汇总到 `QueryResponse.risk_warnings`，presenter 不重复搬运。

## 3. 图表推荐决策表

按顺序判断，命中即停：

| # | 条件 | 结果 |
|---|---|---|
| 1 | `context.request.preferred_chart` 存在且与数据形状兼容（分类列 + 数值列） | 使用该类型 |
| 2 | `rows` 为空 | `table` |
| 3 | 没有数值列 | `table` |
| 4 | 存在 1 个分类列 + 1 个数值列，分类数在 2..12 | 分类列像时间（列名含 `date/time/month/quarter/year`，或值匹配 `\d{4}-Q\d`、`\d{4}-\d{2}`、`\d{4}-\d{2}-\d{2}`）→ `line`；否则 `bar` |
| 5 | 只有 1 个数值列、没有分类列 | `table`（单值不适合饼图） |
| 6 | 分类数 > 12 或多个数值列 | `table`（避免拥挤与歧义） |

数值列判定：`column_types` 为 `INTEGER/REAL/NUMERIC`（不区分大小写）且至少一行能转成数值。

`reason` 用一句中文说明命中原因，例如「1 个分类维度 + 1 个数值聚合列，推荐柱状图对比。」

## 4. ECharts option 模板

`chart_type == table` 时 `chart_config.echarts_option = None`。

柱状图：

```python
{
    "title": {"text": title},
    "tooltip": {"trigger": "axis"},
    "xAxis": {"type": "category", "data": categories},
    "yAxis": {"type": "value", "name": value_column},
    "series": [{"name": value_column, "type": "bar", "data": values}],
}
```

折线图：同上，`series[0].type = "line"`，加 `"smooth": True`。

饼图：

```python
{
    "title": {"text": title},
    "tooltip": {"trigger": "item"},
    "series": [{
        "name": value_column,
        "type": "pie",
        "radius": "60%",
        "data": [{"name": cat, "value": val} for cat, val in pairs],
    }],
}
```

标题建议 `f"{问题摘要} · {图表类型}"` 或使用结果列名，避免空字符串。前端只把它原样交给 `setOption`，不做解释。

## 5. 边界与回退（对应 C20 验收）

| 用例 | 期望 |
|---|---|
| 0 行 | `table`，`chart_config=None` 或 `echarts_option=None`，`reason` 说明无数据 |
| 1 行、1 分类 + 1 数值 | `bar`（单柱可渲染） |
| 全文本列 | `table` |
| 1 行、只有数值列 | `table` |
| 分类数 13+ | `table` |
| `truncated=true` | 原样保留，不参与推荐判定 |
| `preferred_chart="pie"` 但数据是双列明细 | 回退到 bar/line，并在 `reason` 说明 |
| 行里出现 `columns` 之外的键 | 裁剪掉 |
| 行里缺少某列 | 补 `None`，不抛异常 |
| `context.execution_result is None` | 返回 `StageResult(status=FAILED)` 并带 `StructuredError(INTERNAL_ERROR)` |

## 6. 测试清单（pytest 参数化）

1. 四种图表类型各一条推荐断言（`recommended_chart` 与 `chart_config.chart_type` 一致）。
2. 空数据 → `table`。
3. 单行数值 → 不抛异常、返回合法 `PresentationResult`。
4. 全文本 → `table`。
5. 13 个分类 → `table`。
6. 截断透传。
7. `preferred_chart` 兼容时生效、不兼容时回退。
8. 行键裁剪与缺键补 `None`。
9. `echarts_option` 结构：`table` 为 `None`；bar/line 含 `xAxis.data` 与 `series[0].data`；pie 的 `series[0].data` 为 `{name, value}` 列表。

不依赖数据库与模型，纯内存构造 `ExecutionResult` 即可。

## 7. 与 C24 的关系

- C24 要「真实请求得到表格/图表」，presenter 是最后一环；没有它，`QueryResponse.data` 只能为空。
- 装配在 `backend/bootstrap.py`（C 后端）：真实编排器由 A 提供，bootstrap 负责把 presenter 注入 orchestrator；当前 `create_orchestrator` 在非 Mock 分支仍抛 `NotImplementedError`（[bootstrap.py](../../backend/bootstrap.py#L51-L61)）。
- 前端契约不变：`chart_config.echarts_option` 原样消费，`chart_type` 与 option 必须一致（`table` 时 option 为 null）。

## 8. 风险与待确认

1. `row_count` 在截断时的语义：等于返回行数还是命中总数——C24 前与 A 确认；前端 Tag 目前按字面显示。
2. SQLite 的 `column_types` 命名与实际值需对齐（`TEXT/INTEGER/REAL`），否则推荐算法会误判。
3. 多数值列时本清单选择 `table`；若希望分组柱状图，需在 C20 明确并补测试，不要留给前端猜。
