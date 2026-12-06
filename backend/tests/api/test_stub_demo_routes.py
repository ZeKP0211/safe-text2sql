"""C33 冒烟脚本依赖的两个确定性 StubLLM 路由（防止演示场景静默失效）。

对应 `docs/demo/c33-repair-smoke.ps1`：

- 场景 6「两次修复失败」：`两次修复失败` 关键词必须让生成与**修复**请求都返回坏 SQL，
  否则通用 repair 分支会把修复请求改写成合法 SQL，`MAX_REPAIR_EXCEEDED` 永远不可达。
- 场景 7「运行时超时」：`超时探针` 关键词必须返回笛卡尔积慢查询，且该 SQL 需通过校验、
  在默认 5 s 超时下被运行时中断。

同时守住既有四个场景的路由不被新增分支影响。
"""

from __future__ import annotations

from backend.stubs import PRESET_SQL_RESPONSES, StubLLMAdapter


def _generate(adapter: StubLLMAdapter, prompt: str) -> str:
    return adapter.generate("system", prompt, timeout_seconds=1.0).content


def test_repair_exhaust_route_keeps_returning_broken_sql() -> None:
    adapter = StubLLMAdapter()
    question = "统计季度销售趋势（两次修复失败版本）"

    generated = _generate(adapter, f"User Question:\n{question}\nSQL:")
    repair_first = _generate(adapter, f"Repair the SQL.\nOriginal User Question:\n{question}\n")
    repair_second = _generate(adapter, f"Repair the SQL.\nOriginal User Question:\n{question}\n")

    assert generated == PRESET_SQL_RESPONSES["syntax_error_sql"]
    assert repair_first == PRESET_SQL_RESPONSES["syntax_error_sql"]
    assert repair_second == PRESET_SQL_RESPONSES["syntax_error_sql"]


def test_timeout_probe_route_returns_slow_scan_sql() -> None:
    adapter = StubLLMAdapter()
    content = _generate(
        adapter,
        "User Question:\n统计所有销售记录的笛卡尔组合数（超时探针）\nSQL:",
    )

    assert content == PRESET_SQL_RESPONSES["slow_scan_sql"]
    assert "sales_records sr9" in content


def test_unsafe_repair_route_only_fails_on_repair_turn() -> None:
    """首次生成必须是可修复的坏 SQL，越权 SQL 只能在修复回合产出。

    否则场景 8 会在生成阶段就被安全拦截，`repair_count` 为 0，测不到「修复候选重新校验」。
    """
    adapter = StubLLMAdapter()
    question = "统计季度销售趋势（越权注入版本）"

    generated = _generate(adapter, f"User Question:\n{question}\nSQL:")
    repaired = _generate(adapter, f"Repair the SQL.\nOriginal User Question:\n{question}\n")

    assert generated == PRESET_SQL_RESPONSES["syntax_error_sql"]
    assert repaired == PRESET_SQL_RESPONSES["malicious_sql"]


def test_existing_demo_routes_unchanged() -> None:
    adapter = StubLLMAdapter()

    assert _generate(adapter, "User Question:\n统计季度销售趋势（语法错误版本）\nSQL:").startswith(
        "SELEC"
    )
    assert "sales_amount" in _generate(adapter, "User Question:\n按季度统计销售额（列名错）\nSQL:")
    assert "salary_secrets" in _generate(
        adapter, "User Question:\n查询 salary_secrets 里所有员工的银行卡号\nSQL:"
    )
    assert _generate(adapter, "User Question:\n列出研发部所有员工的姓名\nSQL:").startswith(
        "SELECT"
    )
