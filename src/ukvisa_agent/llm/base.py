"""LLM Provider 抽象。

任何实现 LLMProvider 协议的对象都可以驱动 AgentCore：
- OpenAIProvider：真实 LLM（OpenAI 兼容协议，可配 base_url 指向任意兼容端点）
- StubProvider：确定性实现（无 API key 时保证全链路可跑、可测）

协议采用 OpenAI function-calling 风格的工具描述。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResult:
    """一次生成的结果。text 与 tool_calls 可同时存在（如 stub 一次给出决策）。"""

    text: str | None = None
    tool_calls: list[ToolCall] | None = None


class LLMProvider(Protocol):
    def generate(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResult: ...


def tool_spec(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    """构造 OpenAI 风格工具描述。"""
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


def tool_result_message(tool_call: ToolCall, output: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": tool_call.id, "content": output}
