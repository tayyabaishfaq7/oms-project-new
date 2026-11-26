"""Ollama LLM client for local model hosting."""
from typing import Any
import httpx

from lms.config import settings
from lms.llm.base import LLMClient, LLMResponse, ToolCall


class OllamaClient(LLMClient):
    """Client for local Ollama server."""

    def __init__(self, base_url: str | None = None, model: str | None = None):
        self.base_url = (base_url or settings.ollama_url).rstrip("/")
        self.model = model or settings.ollama_model

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        system: str | None = None,
    ) -> LLMResponse:
        url = f"{self.base_url}/api/chat"

        ollama_messages = []
        if system:
            ollama_messages.append({"role": "system", "content": system})

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            if role == "tool":
                ollama_messages.append({
                    "role": "tool",
                    "content": str(content),
                })
            else:
                ollama_messages.append({
                    "role": role,
                    "content": str(content),
                })

        body: dict[str, Any] = {
            "model": self.model,
            "messages": ollama_messages,
            "stream": False,
        }

        if tools:
            ollama_tools = []
            for t in tools:
                ollama_tools.append({
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {}),
                    }
                })
            body["tools"] = ollama_tools

        resp = httpx.post(url, json=body, timeout=60.0)
        resp.raise_for_status()
        data = resp.json()

        message = data.get("message", {})
        text = message.get("content", "")
        raw_tools = message.get("tool_calls", [])

        tool_calls = []
        for rt in raw_tools:
            fn = rt.get("function", {})
            tool_calls.append(
                ToolCall(
                    name=fn.get("name", ""),
                    arguments=fn.get("arguments", {}),
                    call_id=rt.get("id"),
                )
            )

        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            raw=data,
        )
