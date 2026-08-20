"""WhatsApp 通道适配器（Meta WhatsApp Cloud API）。

- send(): 调用 Graph API 发文本消息；
- parse_webhook(): 解析 Meta 的入站 webhook payload；
- 未配置凭据时进入 mock 模式（日志输出），保证本地/CI 可跑。

卡点说明：真实收发需要 Meta Business 账号、WhatsApp Business 号码、
webhook 公网回调与令牌校验；本适配器已实现调用逻辑，配置环境变量即可启用。
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from .base import InboundMessage

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.facebook.com"
DEFAULT_VERSION = "v21.0"


class WhatsAppAdapter:
    def __init__(
        self,
        token: str | None = None,
        phone_number_id: str | None = None,
        verify_token: str | None = None,
        api_version: str = DEFAULT_VERSION,
        http_client: httpx.Client | None = None,
    ):
        self.token = token or os.environ.get("WHATSAPP_TOKEN")
        self.phone_number_id = phone_number_id or os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
        self.verify_token = verify_token or os.environ.get("WHATSAPP_VERIFY_TOKEN")
        self.api_version = api_version
        self._http = http_client or httpx.Client(timeout=15.0)
        self.mock = not (self.token and self.phone_number_id)
        if self.mock:
            logger.warning("WhatsAppAdapter 处于 mock 模式：未配置 WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID")

    @property
    def name(self) -> str:
        return "whatsapp"

    def send(self, contact_id: str, text: str) -> None:
        if self.mock:
            logger.info("[whatsapp:mock] -> %s: %s", contact_id, text)
            return
        url = f"{GRAPH_BASE}/{self.api_version}/{self.phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": contact_id,
            "type": "text",
            "text": {"body": text, "preview_url": False},
        }
        headers = {"Authorization": f"Bearer {self.token}"}
        resp = self._http.post(url, json=payload, headers=headers)
        resp.raise_for_status()

    def verify_webhook(self, mode: str, token: str, challenge: str) -> str | None:
        """Meta 的 webhook 订阅验证（GET /webhook/whatsapp）。"""
        if mode == "subscribe" and token and token == self.verify_token:
            return challenge
        return None

    @staticmethod
    def parse_webhook(payload: dict[str, Any]) -> list[InboundMessage]:
        """解析入站 webhook：取出文本消息。返回 InboundMessage 列表。"""
        out: list[InboundMessage] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    if msg.get("type") != "text":
                        continue
                    text = msg.get("text", {}).get("body", "")
                    contact = msg.get("from", "")
                    if text and contact:
                        out.append(InboundMessage(contact_id=contact, text=text, channel="whatsapp"))
        return out
