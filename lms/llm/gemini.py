"""Google Gemini LLM client using direct HTTP request."""
from typing import Any
import httpx

from lms.config import settings
from lms.llm.base import LLMClient, LLMResponse, ToolCall


class GeminiClient(LLMClient):
    """Client for Google Gemini API."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.api_key = api_key or settings.gemini_api_key
        self.model = model or settings.gemini_model

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        system: str | None = None,
    ) -> LLMResponse:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"

        contents = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            if role == "system":
                continue
            elif role == "tool":
                contents.append({
                    "role": "function",
                    "parts": [{
                        "functionResponse": {
                            "name": m.get("name", "tool"),
                            "response": {"result": content},
                        }
                    }]
                })
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                if content:
                    parts.append({"text": str(content)})
                if "tool_calls" in m:
                    for tc in m["tool_calls"]:
                        parts.append({
                            "functionCall": {
                                "name": tc.get("name"),
                                "args": tc.get("arguments", {}),
                            }
                        })
                contents.append({"role": "model", "parts": parts})
            else:
                contents.append({"role": "user", "parts": [{"text": str(content)}]})

        body: dict[str, Any] = {"contents": contents}
        if system:
            body["system_instruction"] = {"parts": [{"text": system}]}

        if tools:
            func_decls = []
            for t in tools:
                func_decls.append({
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("parameters", {}),
                })
            body["tools"] = [{"functionDeclarations": func_decls}]

        resp = httpx.post(url, json=body, timeout=30.0)
        resp.raise_for_status()
        data = resp.json()

        out_text = []
        tool_calls = []
        candidates = data.get("candidates", [])
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [])
            for p in parts:
                if "text" in p:
                    out_text.append(p["text"])
                if "functionCall" in p:
                    fc = p["functionCall"]
                    tool_calls.append(
                        ToolCall(
                            name=fc.get("name", ""),
                            arguments=fc.get("args", {}),
                            call_id=fc.get("name", ""),
                        )
                    )

        return LLMResponse(
            text="\n".join(out_text),
            tool_calls=tool_calls,
            raw=data,
        )
