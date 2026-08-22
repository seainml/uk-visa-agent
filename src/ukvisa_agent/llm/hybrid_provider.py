"""HybridProvider —— 确定性决策 + LLM 话术（根治 LLM 路径"卡在某一步"）。

架构原则（对应 docs/architecture.md §4）：
- **状态推进由确定性 stub 状态机保证**（建档字段顺序、资格规则、材料校验、阶段转换），
  不会因模型工具调用不稳定而卡住；
- **LLM 只做话术润色**：把 stub 生成的「结构正确的回复草稿」改写为自然口语，
  不参与状态决策、不调用业务工具；
- LLM 润色失败/超时时回退草稿原文，流程不受影响。

实测背景：deepseek-chat 等模型在复杂 system prompt + 多轮历史下
function calling 不可靠（重复调工具、说而不做），纯 LLM 驱动路径反复出现
"选择签证类型后无下文"。Hybrid 将推进权交还确定性状态机，从架构上消除该问题。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from ..llm.base import LLMProvider, LLMResult
from .stub_provider import StubProvider, _last_user_text

logger = logging.getLogger(__name__)

POLISH_SYSTEM = """你是英国签证顾问。系统已根据客户对话状态生成了「回复草稿」，
草稿内容准确（包含要确认的信息与下一个问题），但语气机械。

请把草稿润色为自然、口语化的中文顾问回复：
1. 完整保留草稿中的关键信息（材料名称、校验问题、风险提示、数字/日期/金额）；
2. 保留草稿末尾的问题（如有），不要新增或删除问题；
3. 不要改变流程顺序，不要跳过或提前任何步骤；
4. 长度与草稿相当，简洁、专业、有同理心；
5. 严格只输出「对客户说的话」本身——禁止出现"润色"、"草稿"、"根据您的要求"、
   "以下是..."等任何元评论、解释或前缀，不要用分隔线。

回复草稿：
{draft}
"""

# 润色泄漏标记：出现则视为 LLM 未遵循指令，回退草稿原文
_LEAK_MARKERS = ("润色", "根据您的要求", "草稿", "以下是我", "以下是润色", "---")


def _is_polish_leaked(text: str) -> bool:
    return any(m in text for m in _LEAK_MARKERS)


def _ensure_trailing_question(draft: str, polished: str) -> str:
    """若润色文本丢失了草稿末尾的推进问题（stub 保证草稿以问题结尾），补回。

    避免：LLM 润色改写后不再提问 → 客户下一条消息被误记录到错误字段。
    """
    questions = re.findall(r"[^。！？\n]*[？?]", draft)
    if not questions:
        return polished
    last_q = questions[-1].strip()
    if "？" not in polished and "?" not in polished:
        return polished.rstrip() + " " + last_q
    return polished


class HybridProvider:
    """LLMProvider 协议实现：stub 决策（确定性推进） + LLM 润色（自然话术）。"""

    def __init__(self, stub: StubProvider, llm: LLMProvider):
        self.stub = stub
        self.llm = llm

    def generate(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResult:
        user_text = _last_user_text(messages)
        # 1) 确定性决策：stub 内部执行工具更新状态，返回回复草稿
        draft = self.stub.decide_text(user_text)
        if not draft:
            return LLMResult(text="请稍等，我这边需要确认一下。")
        # 2) LLM 润色（失败或泄漏元评论时回退草稿）
        try:
            result = self.llm.generate(
                POLISH_SYSTEM.format(draft=draft),
                [{"role": "user", "content": "请润色上面的回复草稿。"}],
                [],  # 润色不调用业务工具
            )
            polished = (result.text or "").strip()
            if polished and not _is_polish_leaked(polished):
                return LLMResult(text=_ensure_trailing_question(draft, polished))
            logger.warning("LLM 润色含元评论/异常，回退草稿: %r", (polished or "")[:40])
        except Exception as exc:  # 润色失败不影响流程推进
            logger.warning("LLM 润色失败，回退草稿: %s", exc)
        return LLMResult(text=draft)


def hybrid_factory(stub_factory: Callable[[Any], StubProvider], llm_provider: LLMProvider) -> Callable:
    """构造 HybridProvider 工厂（provider_factory 用，按 case 绑定 stub）。"""

    def make(case) -> HybridProvider:
        return HybridProvider(stub=stub_factory(case), llm=llm_provider)

    return make
