"""OpenAI 兼容 LLM Provider。

使用 openai SDK，任意 OpenAI 兼容端点（OpenAI / DeepSeek / vLLM / Ollama 等）可通过
OPENAI_BASE_URL + OPENAI_API_KEY + OPENAI_MODEL 配置。
"""

from __future__ import annotations

import os
from typing import Any

from .base import LLMResult, ToolCall


class OpenAIProvider:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 800,
    ):
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.base_url = base_url or os.environ.get("OPENAI_BASE_URL")
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.temperature = temperature
        self.max_tokens = max_tokens
        if not self.api_key:
            raise ValueError("OpenAIProvider 需要 OPENAI_API_KEY（或显式传入 api_key）")
        from openai import OpenAI  # 延迟导入，避免无依赖时影响其他 provider

        kwargs: dict[str, Any] = {"api_key": self.api_key}
        if self.base_url:
            kwargs["base_url"] = self.base_url
        self._client = OpenAI(**kwargs)

    def generate(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResult:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        msgs.extend(messages)

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": msgs,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            kwargs["tools"] = tools

        resp = self._client.chat.completions.create(**kwargs)
        choice = resp.choices[0]
        msg = choice.message

        tool_calls: list[ToolCall] | None = None
        if getattr(msg, "tool_calls", None):
            tool_calls = []
            for tc in msg.tool_calls:
                import json

                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                tool_calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))

        return LLMResult(text=msg.content, tool_calls=tool_calls)
