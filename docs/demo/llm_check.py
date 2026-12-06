"""LLM 连通性与配置自检（C 侧排错工具，不参与运行时代码）。

为什么需要它：真实模式下 ``LLM_ERROR`` 只是一个笼统的 error code，具体是
「Key 不对」「端点不对」「模型无权限」「代理配置坏了」都长一个样，排错全靠猜。
本脚本把三件事一次性摊开：

1. **实际生效的配置**（provider / model / endpoint / key 指纹），并按 uvicorn
   ``--env-file`` 的真实语义模拟优先级——``load_dotenv(override=False)``，
   也就是说**已存在的环境变量会静默压过 ``.env``**，这是 403 最常见的原因。
2. **真实发一次最小请求**（不带重试，``attempts`` 就是 1），拿到原始状态码。
3. **按状态码给出可执行结论**，而不是一句「服务暂时异常」。

用法：
    python docs/demo/llm_check.py                      # 只用当前进程环境变量
    python docs/demo/llm_check.py --env-file .env       # 模拟 uvicorn --env-file .env
    python docs/demo/llm_check.py --env-file .env --model deepseek-chat

退出码：
    0 调用成功
    1 认证/权限问题（401/403/402）——Key 与端点/模型不匹配
    2 连不上（网络、代理、DNS）
    3 其他（4xx 请求非法、5xx、超时等）
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

CHECKED_KEYS = ("LLM_PROVIDER", "LLM_MODEL", "OPENAI_API_KEY", "OPENAI_BASE_URL")


def mask_secret(value: str) -> str:
    """只保留前后少量字符，够判断『是哪把钥匙』又不泄露。"""
    if not value:
        return "<空>"
    if len(value) <= 10:
        return value[0] + "*" * (len(value) - 1)
    return f"{value[:6]}...{value[-4:]} (len={len(value)})"


def read_env_file(path: Path) -> dict[str, str]:
    """按 python-dotenv 的最小语义解析 KEY=VALUE，忽略注释与空行。"""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def resolve_effective(file_values: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """返回 (生效值, 来源)，模拟 load_dotenv(override=False)：进程环境优先。"""
    effective: dict[str, str] = {}
    source: dict[str, str] = {}
    for key in CHECKED_KEYS:
        from_process = os.getenv(key, "").strip()
        from_file = file_values.get(key, "").strip()
        if from_process:
            effective[key] = from_process
            source[key] = "进程环境" + ("（覆盖了 .env）" if from_file and from_file != from_process else "")
        elif from_file:
            effective[key] = from_file
            source[key] = ".env"
        else:
            effective[key] = ""
            source[key] = "未设置"
    return effective, source


def print_table(effective: dict[str, str], source: dict[str, str], file_path: Optional[Path]) -> None:
    print("== 生效配置 ==")
    if file_path is not None:
        state = "存在" if file_path.exists() else "不存在"
        print(f".env 文件：{file_path}（{state}）")
    for key in CHECKED_KEYS:
        value = effective[key]
        shown = mask_secret(value) if "KEY" in key else (value or "<空>")
        print(f"  {key:<18} = {shown:<40} ← {source[key]}")

    base_url = effective["OPENAI_BASE_URL"] or "https://api.openai.com/v1（默认）"
    key = effective["OPENAI_API_KEY"]
    if key and effective["OPENAI_BASE_URL"]:
        looks_deepseek = key.startswith("sk-") and len(key) <= 40
        looks_qianfan = key.startswith("bce-v3/") or key.startswith("ALTAK")
        if looks_deepseek and "baidubce" in effective["OPENAI_BASE_URL"]:
            print("  [!] 看起来是 DeepSeek 的 Key 配了千帆（baidubce）端点，必然 401/403。")
        if looks_qianfan and "deepseek.com" in effective["OPENAI_BASE_URL"]:
            print("  [!] 看起来是千帆的 Key 配了 DeepSeek 端点，必然 401/403。")
    print(f"  （实际请求地址：{base_url.rstrip('/')}/chat/completions）")


def probe(model: str, timeout: float, api_key: str, base_url: str) -> tuple[bool, str]:
    """发一次最小请求，返回 (是否成功, 说明)。显式传入生效配置，避免隐式读环境变量。"""
    try:
        from openai import OpenAI
    except ImportError:
        return False, "未安装 openai SDK：pip install -r backend/requirements.txt"

    kwargs: dict[str, object] = {"api_key": api_key, "max_retries": 0, "timeout": timeout}
    if base_url:
        kwargs["base_url"] = base_url

    try:
        client = OpenAI(**kwargs)
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "Reply with exactly: OK"}],
            temperature=0.0,
        )
        content = response.choices[0].message.content if response.choices else ""
        return True, f"模型返回：{str(content)[:60]!r}（请求模型 {model}，响应模型 {response.model}）"
    except Exception as exc:  # noqa: BLE001 - 排错脚本要兜住所有异常
        return False, describe_error(exc)


def describe_error(exc: Exception) -> str:
    """把 SDK 异常翻译成可执行的结论。"""
    exc_type = type(exc).__name__
    status = getattr(exc, "status_code", None)
    text = str(exc)[:200]

    if "Invalid port" in text or exc_type == "InvalidURL":
        return (
            "代理配置无法解析（httpx InvalidURL）。NO_PROXY 里带方括号的 IPv6（如 [::1]）"
            "会让 httpx 直接崩溃；去掉后再试。当前 NO_PROXY=" + os.getenv("NO_PROXY", "<空>")
        )
    if status == 401 or exc_type == "AuthenticationError":
        return (
            "401 认证失败：Key 无效/过期，或 Key 与端点不匹配（DeepSeek Key 打千帆、"
            "千帆 Key 打 DeepSeek 都会这样）。\n"
            "    → 核对 .env 的 OPENAI_API_KEY 与 OPENAI_BASE_URL 是否同一家。"
        )
    if status == 403 or exc_type == "PermissionDeniedError":
        return (
            "403 权限被拒：请求打到服务端了，但这把 Key 无权用这个模型/端点。常见三种：\n"
            "    1) 端点与 Key 不是同一家（最可能，见上面的「生效配置」）；\n"
            "    2) 账号/套餐不包含该模型，或模型名写错（如 deepseek-chat vs deepseek-v3.1）；\n"
            "    3) 网关/中转/风控拦截（IP 白名单、地域限制、账号异常）。\n"
            "    → 先确认 endpoint 打的是哪家，再看该家控制台里这把 Key 的模型权限。"
        )
    if status == 402:
        return "402 余额不足：账户额度用完，充值后再试。"
    if status == 404:
        return "404 路径不存在：OPENAI_BASE_URL 少了 /v1 或多了路径，端点地址写错了。"
    if status == 429 or exc_type == "RateLimitError":
        return "429 限流：请求太频繁或并发过高，降低频率后重试。"
    if exc_type in {"APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout"}:
        return (
            "连不上：网络/代理/DNS 问题。检查是否需要代理，"
            f"以及 HTTPS_PROXY={os.getenv('HTTPS_PROXY', '<空>')} 是否可用。"
        )
    if 500 <= int(status or 0) < 600:
        return f"{status} 服务端错误：对方服务异常，稍后重试。"
    return f"{exc_type}（status={status}）：{text}"


def main() -> int:
    parser = argparse.ArgumentParser(description="LLM 连通性与配置自检")
    parser.add_argument("--env-file", default=None, help="模拟 uvicorn --env-file，例如 .env")
    parser.add_argument("--model", default=None, help="覆盖 LLM_MODEL，用于试探某模型是否有权限")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    file_path = Path(args.env_file) if args.env_file else None
    file_values = read_env_file(file_path) if file_path else {}
    effective, source = resolve_effective(file_values)

    print_table(effective, source, file_path)
    overridden = [key for key in CHECKED_KEYS if "覆盖" in source[key]]
    if overridden:
        print("  [!] 以上变量来自当前进程环境，优先于 .env：", ", ".join(overridden))
        print("      这是 uvicorn --env-file 的行为（load_dotenv(override=False)）。")
        print("      若你想用 .env 里的值，先清掉这些环境变量再启动。")
    print()

    model = args.model or effective["LLM_MODEL"] or "gpt-4o-mini"
    if not effective["OPENAI_API_KEY"]:
        print("[NG] 没有找到 OPENAI_API_KEY：真实模式必然失败。")
        print("  → 用 --env-file .env 启动，或先设置环境变量。")
        return 1

    ok, message = probe(
        model,
        args.timeout,
        effective["OPENAI_API_KEY"],
        effective["OPENAI_BASE_URL"],
    )
    if ok:
        print("[OK] LLM 调用成功：" + message)
        return 0

    print("[NG] LLM 调用失败：" + message)
    if "401" in message or "403" in message or "402" in message:
        return 1
    if "连不上" in message or "代理配置" in message or "网络" in message:
        return 2
    return 3


if __name__ == "__main__":
    sys.exit(main())
