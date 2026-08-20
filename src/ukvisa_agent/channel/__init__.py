"""通道层：ChannelAdapter 协议 + WhatsApp / CLI / Scripted 实现。"""

from .base import ChannelAdapter, InboundMessage
from .cli import main as cli_main
from .scripted import ScriptedChannel
from .whatsapp import WhatsAppAdapter

__all__ = ["ChannelAdapter", "InboundMessage", "WhatsAppAdapter", "ScriptedChannel", "cli_main"]
