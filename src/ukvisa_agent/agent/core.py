"""AgentCore —— 对话处理核心。

实现 agentic loop：generate → 执行工具 → 把 assistant tool_calls 消息与 tool 结果
回填进对话 → 再生成，直到产出最终文本。
对 provider 无感：StubProvider（确定性）与 OpenAIProvider（真实 LLM）走同一协议。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..knowledge.loader import KnowledgeBase
from ..llm.base import LLMProvider
from ..llm.stub_provider import StubProvider
from ..models import Case, Message, Role
from .prompts import build_system_prompt
from .tools import execute_tool, tool_definitions

MAX_ITERATIONS = 6


class AgentCore:
    def __init__(
        self,
        provider_factory: Callable[[Case], LLMProvider],
        knowledge: KnowledgeBase,
        max_iterations: int = MAX_ITERATIONS,
    ):
        """provider_factory: 按 case 构造 LLM provider（stub 需要绑定当前 case）。"""
        self.provider_factory = provider_factory
        self.knowledge = knowledge
        self.max_iterations = max_iterations
        self._tools = tool_definitions()

    def handle(
        self,
        case: Case,
        user_text: str,
        attachments: list[str] | None = None,
        on_step: Callable[[dict], None] | None = None,
    ) -> list[str]:
        """处理一条用户消息，返回 agent 的回复文本列表。会直接修改 case（消息、状态、材料）。

        on_step: 可选进度回调，事件 dict：
          {"type": "llm_start", "iteration": int}
          {"type": "llm_done", "iteration": int, "tool_calls": int}
          {"type": "tool", "tool": str, "args": dict}
          用于向用户展示「正在处理/等待多久」的中间进度。
        """
        case.messages.append(Message(role=Role.USER, text=user_text, attachments=attachments or []))
        case.touch()

        system = build_system_prompt(case, self.knowledge)
        messages: list[dict[str, Any]] = [
            {"role": m.role.value, "content": m.text} for m in case.messages
        ]
        replies: list[str] = []
        provider = self.provider_factory(case)
        # 工具循环保护：同一工具+参数在本轮连续重复 ≥3 次 → 强制出文本，防止 LLM 卡死在工具调用
        last_call: tuple | None = None
        repeat_count = 0
        state_before = _state_fingerprint(case)
        executed_any = False

        for iteration in range(self.max_iterations):
            if on_step:
                on_step({"type": "llm_start", "iteration": iteration})
            result = provider.generate(system, messages, self._tools)
            if on_step:
                on_step(
                    {
                        "type": "llm_done",
                        "iteration": iteration,
                        "tool_calls": len(result.tool_calls or []),
                    }
                )
            executed = False
            if result.tool_calls:
                call_key = tuple(sorted((tc.name, str(sorted(tc.arguments.items()))) for tc in result.tool_calls))
                if call_key == last_call:
                    repeat_count += 1
                else:
                    last_call, repeat_count = call_key, 0
                if repeat_count >= 3:
                    replies.append("我这边遇到一点状态同步问题，请稍等，我们继续。")
                    break
                # 1) 把 assistant 的 tool_calls 消息写入对话（OpenAI 协议要求）
                messages.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in result.tool_calls
                        ],
                    }
                )
                # 2) 逐个执行并回填 tool 结果
                for tc in result.tool_calls:
                    if on_step:
                        on_step({"type": "tool", "tool": tc.name, "args": tc.arguments})
                    output = execute_tool(case, self.knowledge, tc)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": output})
                    executed = True
                    executed_any = True
            if result.text:
                replies.append(result.text)
                break
            if not executed:
                break

        # 纠偏兜底：LLM 声称"已记录/已登记"但状态未变化（没调用工具）→ 重试一次
        if replies and not executed_any and _claims_recording(replies) and _state_fingerprint(case) == state_before:
            nudge = (
                "\n\n[系统纠偏] 你声称已记录/已登记客户信息，但系统状态没有更新——本轮没有任何工具调用。"
                "请立即调用对应工具（update_profile / set_eligibility / record_check / update_document 等）完成记录，"
                "然后再回复客户并继续提问下一个问题。"
            )
            if on_step:
                on_step({"type": "retry", "reason": "claimed-recording-without-tool-call"})
            result = provider.generate(system + nudge, messages, self._tools)
            if result.tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in result.tool_calls
                        ],
                    }
                )
                for tc in result.tool_calls:
                    if on_step:
                        on_step({"type": "tool", "tool": tc.name, "args": tc.arguments})
                    output = execute_tool(case, self.knowledge, tc)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": output})
            if result.text:
                replies = [result.text]  # 以纠偏后的回复为准

        if replies:
            case.messages.append(Message(role=Role.ASSISTANT, text="\n\n".join(replies)))
            case.touch()
        return replies


_STATE_FIELDS = ("profile", "documents", "eligibility", "stage", "risks", "human_handoff", "pending")
_CLAIM_WORDS = ("记录", "登记", "已记录", "已登记", "记下", "确认收到", "我记一下")


def _state_fingerprint(case: Case) -> str:
    return json.dumps(
        {k: getattr(case, k) for k in _STATE_FIELDS},
        default=str,
        sort_keys=True,
        ensure_ascii=False,
    )


def _claims_recording(replies: list[str]) -> bool:
    text = "".join(replies)
    return any(w in text for w in _CLAIM_WORDS)


def stub_factory(knowledge: KnowledgeBase):
    """构造 StubProvider 工厂（每次会话绑定当前 case）。"""

    def make(case: Case) -> StubProvider:
        return StubProvider(knowledge=knowledge, case=case)

    return make


def openai_factory(provider: LLMProvider | None = None):
    """构造 OpenAIProvider 工厂（共享实例）。"""

    def make(_case: Case) -> LLMProvider:
        if provider is not None:
            return provider
        from ..llm.openai_provider import OpenAIProvider

        return OpenAIProvider()

    return make
