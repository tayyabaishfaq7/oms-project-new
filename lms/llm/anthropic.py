"""Anthropic LLM client implementation."""
import json
from typing import Any

from lms.config import settings
from lms.llm.base import LLMClient, LLMResponse, ToolCall


class AnthropicClient(LLMClient):
    """Client for Anthropic Claude models."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.api_key = api_key or settings.anthropic_api_key
        self.model = model or settings.anthropic_model

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        system: str | None = None,
    ) -> LLMResponse:
        import anthropic

        client = anthropic.Anthropic(api_key=self.api_key)

        # Build Anthropic tools schema
        anthropic_tools = []
        if tools:
            for t in tools:
                anthropic_tools.append({
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "input_schema": t.get("parameters", {"type": "object", "properties": {}}),
                })

        # Format messages
        claude_messages = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            if role == "system":
                continue
            elif role == "tool":
                claude_messages.append({
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": m.get("tool_call_id", "call_1"),
                            "content": content if isinstance(content, str) else json.dumps(content),
                        }
                    ],
                })
            elif role == "assistant" and "tool_calls" in m:
                tool_uses = []
                if content:
                    tool_uses.append({"type": "text", "text": str(content)})
                for tc in m["tool_calls"]:
                    tool_uses.append({
                        "type": "tool_use",
                        "id": tc.get("call_id") or tc.get("id", "call_1"),
                        "name": tc.get("name"),
                        "input": tc.get("arguments", {}),
                    })
                claude_messages.append({"role": "assistant", "content": tool_uses})
            else:
                claude_messages.append({"role": role, "content": str(content)})

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": claude_messages,
            "max_tokens": 1024,
        }
        if system:
            kwargs["system"] = system
        if anthropic_tools:
            kwargs["tools"] = anthropic_tools

        response = client.messages.create(**kwargs)

        out_text = []
        tool_calls = []
        for block in response.content:
            if getattr(block, "type", "") == "text":
                out_text.append(block.text)
            elif getattr(block, "type", "") == "tool_use":
                tool_calls.append(
                    ToolCall(
                        name=block.name,
                        arguments=block.input,
                        call_id=block.id,
                    )
                )

        return LLMResponse(
            text="\n".join(out_text),
            tool_calls=tool_calls,
            raw=response,
        )
