"""通道抽象。

ChannelAdapter 是外部渠道的唯一接入点：实现 send() 即可接入新渠道
（WhatsApp / Telegram / CLI / 脚本）。入站消息统一为 InboundMessage。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class InboundMessage:
    contact_id: str
    text: str
    attachments: list[str] = field(default_factory=list)
    channel: str = "whatsapp"


class ChannelAdapter(Protocol):
    """出站通道。入站由各渠道的 webhook/循环负责解析成 InboundMessage。"""

    def send(self, contact_id: str, text: str) -> None: ...

    @property
    def name(self) -> str: ...
