"""Base interfaces and data structures for LLM providers."""
from dataclasses import dataclass, field
from typing import Any, Protocol

from lms.config import settings


@dataclass
class ToolCall:
    """A tool invocation requested by the model."""
    name: str
    arguments: dict[str, Any]
    call_id: str | None = None


@dataclass
class LLMResponse:
    """Unified response from any LLM provider."""
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None


class LLMClient(Protocol):
    """Protocol that every LLM provider implementation must satisfy."""

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        system: str | None = None,
    ) -> LLMResponse:
        """Generate a response given a conversation history and optional tool definitions."""
        ...


def get_llm(provider: str | None = None) -> LLMClient:
    """Return an instance of the configured LLM client."""
    prov = (provider or settings.llm_provider).lower().strip()
    if prov == "auto":
        if settings.anthropic_api_key:
            prov = "anthropic"
        elif settings.gemini_api_key:
            prov = "gemini"
        else:
            prov = "ollama"
    if prov == "fake":
        from lms.llm.fake import FakeLLMClient
        return FakeLLMClient()
    if prov == "anthropic":
        from lms.llm.anthropic import AnthropicClient
        return AnthropicClient()
    if prov == "gemini":
        from lms.llm.gemini import GeminiClient
        return GeminiClient()
    if prov == "ollama":
        from lms.llm.ollama import OllamaClient
        return OllamaClient()
    raise ValueError(f"Unsupported LLM provider: {prov}")
