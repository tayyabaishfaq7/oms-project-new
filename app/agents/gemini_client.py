"""
GEMINI ADAPTER  (Google AI Studio key, free tier available)

runner.py talks to a client that looks like Anthropic's:  client.messages.create(system=, tools=, messages=)
and gets back  .stop_reason  and  .content  blocks (text / tool_use).
This class offers the SAME interface but sends the request to Gemini's REST API (generateContent) and
translates the answer back. So the tools, the organization scoping, the logging and the tests work the
same with Claude, Ollama and Gemini.
"""
import json
import uuid
from types import SimpleNamespace

import httpx

# Google Gemini REST endpoint.
API_BASE = "https://generativelanguage.googleapis.com/v1beta"
# JSON-schema keywords Gemini accepts; everything else is removed from the tool schemas.
_SCHEMA_KEYS = {"type", "description", "enum", "items", "properties", "required", "format", "nullable", "minimum", "maximum"}


class GeminiUnavailable(Exception):
    """Key missing/invalid, quota used up, or Gemini not reachable. The message tells the user what to do."""


# Looks like the Anthropic client (client.messages.create) but talks to the Gemini API.
class GeminiClient:
    small_model = False

    def __init__(self, api_key: str, model: str, timeout: float = 120, http: httpx.Client | None = None, base_url: str = API_BASE):
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")
        self.http = http or httpx.Client(timeout=timeout)
        self.messages = SimpleNamespace(create=self._create)

    # ---------- request ----------
    # Remove schema keywords Gemini does not understand.
    @classmethod
    def _clean(cls, schema):
        """Keep only the JSON-schema keywords Gemini accepts."""
        if isinstance(schema, dict):
            out = {}
            for k, v in schema.items():
                if k == "properties" and isinstance(v, dict):
                    out[k] = {name: cls._clean(s) for name, s in v.items()}
                elif k in _SCHEMA_KEYS:
                    out[k] = cls._clean(v)
            return out
        if isinstance(schema, list):
            return [cls._clean(x) for x in schema]
        return schema

    # Convert our tool list to Gemini 'functionDeclarations'.
    @classmethod
    def _tools(cls, tools) -> list[dict]:
        decls = []
        for t in tools or []:
            d = {"name": t["name"], "description": t["description"]}
            params = cls._clean(t.get("input_schema") or {})
            if params.get("properties"):                      # Gemini rejects an object with no properties
                if not params.get("required"):
                    params.pop("required", None)
                d["parameters"] = params
            decls.append(d)
        return [{"functionDeclarations": decls}] if decls else []

    # Convert the conversation to Gemini 'contents' (roles user/model, functionCall / functionResponse parts).
    @staticmethod
    def _convert(messages) -> list[dict]:
        out = []
        names: dict[str, str] = {}                                     # tool_use id -> tool name
        for m in messages:
            role, content = m["role"], m["content"]
            if isinstance(content, str):
                out.append({"role": "model" if role == "assistant" else "user", "parts": [{"text": content}]})
            elif role == "assistant":                                  # text + tool_use blocks
                parts = []
                for b in content:
                    if b.type == "text" and b.text:
                        parts.append({"text": b.text})
                    elif b.type == "tool_use":
                        names[b.id] = b.name
                        p = {"functionCall": {"name": b.name, "args": b.input or {}}}
                        sig = getattr(b, "thought_signature", None)    # Gemini 3 needs this echoed back
                        if sig:
                            p["thoughtSignature"] = sig
                        parts.append(p)
                out.append({"role": "model", "parts": parts or [{"text": "..."}]})
            else:                                                      # user message holding tool_result dicts
                parts = []
                for r in content:
                    try:
                        value = json.loads(r["content"])
                    except (TypeError, ValueError):
                        value = r["content"]
                    parts.append({"functionResponse": {"name": names.get(r["tool_use_id"], "tool"),
                                                       "response": value if isinstance(value, dict) else {"result": value}}})
                out.append({"role": "user", "parts": parts})
        return out

    # ---------- call ----------
    # Send the request to Gemini generateContent and translate the reply back. HTTP errors become clear GeminiUnavailable
    # messages (bad key, unknown model, quota).
    def _create(self, *, model=None, max_tokens=1800, system="", tools=None, messages=None, **_):
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": self._convert(messages or []),
                   "generationConfig": {"temperature": 0.1, "maxOutputTokens": max(max_tokens, 1800)}}
        declared = self._tools(tools)
        if declared:
            payload["tools"] = declared
        url = f"{self.base_url}/models/{self.model}:generateContent"
        try:
            r = self.http.post(url, json=payload, headers={"x-goog-api-key": self.api_key})   # key in header, not in the URL
        except httpx.HTTPError:
            raise GeminiUnavailable("Cannot reach the Gemini API. Check the internet connection and try again.")
        if r.status_code in (400, 401, 403):
            detail = ""
            try:
                detail = r.json().get("error", {}).get("message", "")
            except ValueError:
                pass
            if r.status_code == 400 and "API key" not in detail:
                r.raise_for_status()                                   # a real bad request: shows up as a 502 + server log
            raise GeminiUnavailable("Gemini rejected the API key. Check GEMINI_API_KEY in .env (key from aistudio.google.com).")
        if r.status_code == 404:
            raise GeminiUnavailable(f"Gemini model '{self.model}' was not found. Set GEMINI_MODEL to a model listed in Google AI Studio.")
        if r.status_code == 429:
            raise GeminiUnavailable("Gemini free quota / rate limit reached. Wait a minute and try again, or use another model.")
        r.raise_for_status()

        cands = r.json().get("candidates") or []
        parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
        blocks, calls = [], 0
        for p in parts:
            if p.get("thought"):                                       # thinking summary, not part of the answer
                continue
            if p.get("text"):
                blocks.append(SimpleNamespace(type="text", text=p["text"]))
            elif "functionCall" in p:
                fc = p["functionCall"]
                calls += 1
                blocks.append(SimpleNamespace(type="tool_use", id=f"call_{uuid.uuid4().hex[:12]}", name=fc.get("name", ""),
                                              input=fc.get("args") or {}, thought_signature=p.get("thoughtSignature")))
        return SimpleNamespace(stop_reason="tool_use" if calls else "end_turn", content=blocks)
