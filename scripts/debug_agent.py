#!/usr/bin/env python3
"""DeerFlow 2.0 纯 Python 后端调试入口脚本（零前端、适合 IDE 断点跟踪源码）。

常用运行方式（请在仓库根目录执行）：
1. 离线环境体检（无需 API Key，验证 config / 模型 / Subagents / Skills 是否就绪）：
   uv run --no-sync --project backend python scripts/debug_agent.py --inspect

2. 单轮调试（默认开启 Multi-Agent Subagents + Plan Mode）：
   uv run --no-sync --project backend python scripts/debug_agent.py \
     --prompt "请拆解两个并行子任务，分别调研当前工作区文件和 Python 版本并汇总"

3. 多轮交互式 CLI（自带本地 MemorySaver 多轮持久化记忆）：
   uv run --no-sync --project backend python scripts/debug_agent.py

推荐 IDE 源码断点位置（用于逐层吃透 DeerFlow 后端）：
- 入口组装：backend/packages/harness/deerflow/client.py -> DeerFlowClient._ensure_agent()
- 中间件链：backend/packages/harness/deerflow/agents/lead_agent/agent.py -> build_middlewares()
- 子代理派发：backend/packages/harness/deerflow/subagents/executor.py -> SubagentExecutor.execute_async()
- MCP 工具装载：backend/packages/harness/deerflow/mcp/tools.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_INSPECT_PLACEHOLDER = "__DEERFLOW_INSPECT_PLACEHOLDER__"


def _load_env() -> None:
    """加载仓库根目录 .env 文件（不覆盖当前 shell 已显式导出的变量）。"""
    env_file = PROJECT_ROOT / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=False)
    os.environ.setdefault("DEER_FLOW_PROJECT_ROOT", str(PROJECT_ROOT))


def _find_referenced_env_vars(config_path: Path) -> list[str]:
    """扫描 config.yaml 中通过 $ENV_VAR 引用的环境变量名。"""
    if not config_path.exists():
        return []
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    found: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, str) and re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", node):
            var_name = node[1:]
            if var_name not in found:
                found.append(var_name)
        elif isinstance(node, dict):
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(raw)
    return found


def _prepare_env_for_config(config_path: Path, *, inspect_mode: bool) -> list[str]:
    """检查 config.yaml 引用的环境变量；--inspect 模式下临时注入占位以完成离线体检。"""
    missing = [var for var in _find_referenced_env_vars(config_path) if not os.getenv(var)]
    if inspect_mode:
        for var in missing:
            os.environ[var] = _INSPECT_PLACEHOLDER
    return missing


def _truncate(text: str, limit: int = 300) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f" ... (已截断，总长 {len(text)} 字符)"


def _print_inspect(client: Any, args: argparse.Namespace, missing_env_vars: list[str]) -> None:
    """离线检查核心配置、模型、Subagents、Skills 与可用工具。"""
    from deerflow.config.app_config import get_app_config
    from deerflow.subagents import get_available_subagent_names, get_subagent_config

    app_config = get_app_config()
    models_info = client.list_models()
    skills_info = client.list_skills()
    subagent_names = get_available_subagent_names(app_config=app_config)

    print("=" * 72)
    print("DeerFlow 2.0 纯 Python 后端环境体检 (--inspect)")
    print("=" * 72)
    print(f"项目根目录     : {PROJECT_ROOT}")
    print(f"配置文件       : {args.config or (PROJECT_ROOT / 'config.yaml')}")
    print(f"Sandbox 提供商 : {app_config.sandbox.use if app_config.sandbox else '未配置'}")
    print(f"Subagent 开关  : {'启用' if not args.no_subagents else '关闭'}")
    print(f"Plan Mode 开关 : {'启用' if args.plan else '关闭'}")
    print(f"Memory 开关    : {'启用' if (app_config.memory and app_config.memory.enabled) else '关闭'}")
    print(f"递归上限       : {app_config.recursion_limit}")
    if missing_env_vars:
        print(f"待配置环境变量 : {', '.join(missing_env_vars)} (请在 .env 中填写)")
    else:
        print("环境变量状态   : 已就绪")

    print("\n[1] 已配置的模型列表：")
    for m in models_info.get("models", []):
        name = m.get("name")
        display = m.get("display_name") or name
        thinking = m.get("supports_thinking", False)
        print(f"  - {name} ({display}) | supports_thinking={thinking}")

    print("\n[2] 已注册的 Subagent 类型（多智能体可委派角色）：")
    for name in subagent_names:
        cfg = get_subagent_config(name, app_config=app_config)
        if cfg:
            print(f"  - {name} | max_turns={cfg.max_turns} | timeout={cfg.timeout_seconds}s")
        else:
            print(f"  - {name}")

    print("\n[3] 已扫描到的 Skills 数量：", len(skills_info.get("skills", [])))
    for skill in skills_info.get("skills", [])[:8]:
        status = "ON " if skill.get("enabled") else "OFF"
        print(f"  - [{status}] {skill.get('name')}: {_truncate(str(skill.get('description', '')), 60)}")
    if len(skills_info.get("skills", [])) > 8:
        print(f"  ... 共 {len(skills_info.get('skills', []))} 个技能")

    print("\n[4] 下一步：")
    print("  1) 在 .env 中填好你的厂商 API Key（如 DEEPSEEK_API_KEY）")
    print('  2) 运行: uv run --no-sync --project backend python scripts/debug_agent.py --prompt "你好，请列出当前可用能力"')
    print("=" * 72)


def _check_api_key_ready(model_name: str | None) -> bool:
    """检查目标模型是否配置了有效的非占位 API Key。"""
    from deerflow.config.app_config import get_app_config

    app_config = get_app_config()
    if not app_config.models:
        print("[错误] config.yaml 中未配置任何模型。", file=sys.stderr)
        return False

    target = app_config.get_model_config(model_name) if model_name else app_config.models[0]
    if target is None:
        print(f"[错误] 找不到模型配置: {model_name}", file=sys.stderr)
        return False

    raw_extra = target.model_extra or {}
    api_key = raw_extra.get("api_key", "")
    if not api_key or str(api_key) == _INSPECT_PLACEHOLDER or str(api_key).startswith("$") or "your-" in str(api_key):
        print(
            f"[提示] 模型 '{target.name}' 尚未检测到有效的 API Key。\n"
            f"请先编辑 {PROJECT_ROOT / '.env'}，取消注释并填入对应厂商的密钥后再运行。\n"
            f"如果只想先离线验证环境，请运行：--inspect",
            file=sys.stderr,
        )
        return False
    return True


def _run_turn(client: Any, prompt: str, *, thread_id: str, verbose_values: bool = False) -> None:
    """流式执行一轮对话，并在终端结构化打印 Agent / Tool / Subagent 事件。"""
    print(f"\n>>> [Thread: {thread_id}] User: {prompt}\n")
    streaming_ai = False

    for event in client.stream(prompt, thread_id=thread_id):
        etype = event.type
        data = event.data

        if etype == "messages-tuple":
            mtype = data.get("type")
            if mtype == "ai":
                content = data.get("content", "")
                tool_calls = data.get("tool_calls") or []
                if content:
                    if not streaming_ai:
                        print("[Lead Agent] ", end="", flush=True)
                        streaming_ai = True
                    print(content, end="", flush=True)
                if tool_calls:
                    if streaming_ai:
                        print()
                        streaming_ai = False
                    for tc in tool_calls:
                        tc_name = tc.get("name", "unknown")
                        tc_args = json.dumps(tc.get("args", {}), ensure_ascii=False)
                        print(f"\n  -> [Tool Call] {tc_name}({_truncate(tc_args, 240)})")
            elif mtype == "tool":
                if streaming_ai:
                    print()
                    streaming_ai = False
                tname = data.get("name", "tool")
                tcontent = _truncate(str(data.get("content", "")).replace("\n", " "), 260)
                print(f"  <- [Tool Result:{tname}] {tcontent}")

        elif etype == "custom":
            if streaming_ai:
                print()
                streaming_ai = False
            # Subagent 执行状态（task_started / task_running / task_completed 等）会以 custom 事件推送
            payload = json.dumps(data, ensure_ascii=False, default=str)
            print(f"  ** [Subagent / Custom Event] {_truncate(payload, 320)}")

        elif etype == "values" and verbose_values:
            if streaming_ai:
                print()
                streaming_ai = False
            todos = data.get("todos")
            artifacts = data.get("artifacts")
            if todos:
                print(f"  == [Todos Snapshot] {len(todos)} 项")
            if artifacts:
                print(f"  == [Artifacts] {artifacts}")

        elif etype == "end":
            if streaming_ai:
                print()
                streaming_ai = False
            usage = data.get("usage")
            if usage:
                print(f"\n[完成] Token 用量: {json.dumps(usage, ensure_ascii=False)}")
            else:
                print("\n[完成]")


def main() -> int:
    _load_env()

    parser = argparse.ArgumentParser(description="DeerFlow 2.0 纯 Python 后端调试入口")
    parser.add_argument("--config", type=str, default=None, help="指定 config.yaml 路径（默认项目根目录）")
    parser.add_argument("--model", type=str, default=None, help="覆盖 config.yaml 默认模型名称")
    parser.add_argument("--thread", type=str, default=None, help="指定会话 thread_id（默认自动生成）")
    parser.add_argument("--prompt", type=str, default=None, help="单轮执行的提示词；省略则进入多轮交互模式")
    parser.add_argument("--no-subagents", action="store_true", help="关闭多智能体 Subagent 委派（默认开启）")
    parser.add_argument("--plan", action="store_true", help="启用 Plan Mode（挂载 TodoMiddleware）")
    parser.add_argument("--thinking", action="store_true", help="启用模型思考模式（需所选模型支持）")
    parser.add_argument("--verbose-values", action="store_true", help="打印 values 状态快照摘要")
    parser.add_argument("--inspect", action="store_true", help="离线体检环境与架构组件（无需 API Key）")
    args = parser.parse_args()

    config_path = Path(args.config) if args.config else (PROJECT_ROOT / "config.yaml")
    missing_env_vars = _prepare_env_for_config(config_path, inspect_mode=args.inspect)

    if not args.inspect and missing_env_vars:
        print(
            f"[提示] config.yaml 引用了尚未设置的环境变量: {', '.join(missing_env_vars)}\n"
            f"请先编辑 {PROJECT_ROOT / '.env'} 填入对应厂商 API Key，或先运行 --inspect 做离线体检。",
            file=sys.stderr,
        )
        return 1

    from deerflow.client import DeerFlowClient

    # 使用内存 Checkpointer 支持同一进程内的多轮上下文记忆；
    # 如需跨进程持久化，可改为 langgraph.checkpoint.sqlite.SqliteSaver
    checkpointer = MemorySaver()

    client = DeerFlowClient(
        config_path=str(config_path),
        checkpointer=checkpointer,
        model_name=args.model,
        thinking_enabled=args.thinking,
        subagent_enabled=not args.no_subagents,
        plan_mode=args.plan,
    )

    if args.inspect:
        _print_inspect(client, args, missing_env_vars)
        return 0

    if not _check_api_key_ready(args.model):
        return 1

    thread_id = args.thread or f"debug-{uuid.uuid4().hex[:8]}"

    if args.prompt:
        _run_turn(client, args.prompt, thread_id=thread_id, verbose_values=args.verbose_values)
        return 0

    print("=" * 72)
    print(f"DeerFlow 2.0 纯 Python 多轮调试终端 | thread_id={thread_id}")
    print(f"Subagents={'ON' if not args.no_subagents else 'OFF'} | PlanMode={'ON' if args.plan else 'OFF'}")
    print("输入问题直接回车；输入 /new 开启新线程；输入 /exit 或 Ctrl+C 退出。")
    print("=" * 72)

    while True:
        try:
            user_input = input("\n你 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已退出调试终端。")
            break

        if not user_input:
            continue
        if user_input.lower() in {"/exit", "/quit", "exit", "quit"}:
            print("已退出调试终端。")
            break
        if user_input.lower() == "/new":
            thread_id = f"debug-{uuid.uuid4().hex[:8]}"
            print(f"已切换到新会话线程: {thread_id}")
            continue

        _run_turn(client, user_input, thread_id=thread_id, verbose_values=args.verbose_values)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
