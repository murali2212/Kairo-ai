"""Wire dialects: OpenAI chat-completions, Anthropic Messages, Gemini."""

from __future__ import annotations

from kairo.models.dialects.anthropic import AnthropicDialect
from kairo.models.dialects.base import Dialect
from kairo.models.dialects.gemini import GeminiDialect
from kairo.models.dialects.openai import OpenAIDialect

DIALECTS: dict[str, Dialect] = {
    "openai": OpenAIDialect(),
    "anthropic": AnthropicDialect(),
    "gemini": GeminiDialect(),
}

__all__ = ["DIALECTS", "AnthropicDialect", "GeminiDialect", "OpenAIDialect"]
