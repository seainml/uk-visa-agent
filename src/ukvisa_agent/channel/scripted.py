"""脚本化通道：按脚本喂消息并收集回复。用于测试与评测（黑盒驱动 agent）。"""

from __future__ import annotations

from typing import Any


class ScriptedChannel:
    """包装 ConversationManager，按脚本驱动对话。"""

    def __init__(self, manager):
        self.manager = manager
        self.contact_id = "eval-user"
        self.replies: list[list[str]] = []

    def run(self, script: list[dict[str, Any]]) -> list[list[str]]:
        """script: [{"user": "...", "expect": {"contains": [...]}}, ...]"""
        self.replies = []
        for turn in script:
            text = turn["user"]
            replies = self.manager.handle_message(self.contact_id, text, channel="scripted")
            self.replies.append(replies)
        return self.replies

    def case(self):
        return self.manager.get_case(self.contact_id, channel="scripted")

    # ChannelAdapter 协议（发送方在这里无出站需求，仅为类型兼容）
    @property
    def name(self) -> str:
        return "scripted"

    def send(self, contact_id: str, text: str) -> None:  # pragma: no cover
        raise NotImplementedError("ScriptedChannel 不出站；回复收集在 replies 中")
