"""LLM 模拟客户（agent-to-agent 评测用户侧）。

真实 LLM 的提问顺序与确定性 stub 不同，脚本化用户无法应答。
评测真实 LLM 时用本模拟器扮演客户：给定 persona（背景画像），
按顾问的每个问题作答，直到流程结束（delivered / 达到最大轮数）。

persona 字段见 data/eval/*.yaml 的 persona 段。
"""

from __future__ import annotations

import json
from typing import Any

USER_SYSTEM = """你正在模拟一位申请英国签证的客户，与签证顾问（AI）通过 WhatsApp 文字对话。

【你的背景画像】（以此为唯一事实来源，不要编造画像外的信息）
{persona}

【回答要求】
1. 只回答顾问当前问的问题，简短自然（1-2 句话），像真实客户；
2. 顾问问画像里已有的信息时，直接给出；问没有的信息时，回答"不太清楚"；
3. 顾问问"是否符合/是否可以/是否有"类问题时，按画像回答"符合/是/可以"或"不符合/没有"；
4. 顾问让你提供/确认某份材料时，按画像中对应的材料字段回答；
5. 全程不要主动透露画像之外的信息，不要解释流程。
"""


class LLMUserSimulator:
    def __init__(self, persona: dict[str, Any], provider):
        self.persona = persona
        self.provider = provider
        self.system = USER_SYSTEM.format(persona=json.dumps(persona, ensure_ascii=False, indent=2))

    def respond(self, consultant_msg: str) -> str:
        """根据顾问的话返回客户回复。"""
        result = self.provider.generate(
            self.system,
            [{"role": "user", "content": consultant_msg}],
            [],  # 客户不调用工具
        )
        return (result.text or "嗯嗯").strip()

    def build_conversation(self, consultant_msgs: list[str]) -> list[dict]:
        """离线回放（可选）：按历史顾问消息生成客户回复。"""
        messages: list[dict] = []
        out: list[str] = []
        for msg in consultant_msgs:
            messages.append({"role": "user", "content": msg})
            reply = self.provider.generate(self.system, messages, []).text or ""
            out.append(reply)
            messages.append({"role": "assistant", "content": reply})
        return out
