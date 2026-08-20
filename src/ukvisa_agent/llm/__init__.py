"""LLM 层：Provider 抽象与实现。"""

from .base import LLMProvider, LLMResult, ToolCall, tool_result_message, tool_spec
from .openai_provider import OpenAIProvider
from .stub_provider import StubProvider

__all__ = [
    "LLMProvider",
    "LLMResult",
    "ToolCall",
    "tool_result_message",
    "tool_spec",
    "OpenAIProvider",
    "StubProvider",
]
