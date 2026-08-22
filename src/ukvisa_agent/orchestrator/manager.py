"""ConversationManager —— 消息路由与会话生命周期。

职责：按 contact 取/建 case → 交给 AgentCore 处理 → 持久化 → 返回回复。
通道层负责收发，manager 不感知具体渠道。
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from ..agent.core import AgentCore
from ..models import Case, Stage
from .store import SessionStore


class ConversationManager:
    def __init__(self, agent: AgentCore, store: SessionStore):
        self.agent = agent
        self.store = store

    def handle_message(
        self,
        contact_id: str,
        text: str,
        channel: str = "whatsapp",
        attachments: list[str] | None = None,
        on_step: Callable[[dict], None] | None = None,
    ) -> list[str]:
        """处理一条入站消息，返回 agent 回复列表（调用方负责发送）。

        on_step: 透传给 AgentCore 的进度回调（"正在处理/工具执行"中间态）。
        """
        case = self.store.find_by_contact(contact_id, channel)
        if case is None:
            case = Case(
                case_id=f"case-{uuid.uuid4().hex[:12]}",
                contact_id=contact_id,
                channel=channel,
                stage=Stage.NEW,
            )
        replies = self.agent.handle(case, text, attachments, on_step=on_step)
        self.store.save(case)
        return replies

    def get_case(self, contact_id: str, channel: str = "whatsapp") -> Case | None:
        return self.store.find_by_contact(contact_id, channel)
