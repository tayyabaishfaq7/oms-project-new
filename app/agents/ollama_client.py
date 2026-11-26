"""
OLLAMA ADAPTER  (a small LLM running on your own PC, no API key, no internet)

runner.py talks to a client that looks like Anthropic's:  client.messages.create(system=, tools=, messages=)
and gets back  .stop_reason  and  .content  blocks (text / tool_use).
This class offers the SAME interface but sends the request to Ollama's  POST /api/chat  and translates
the answer back. So the tools, the organization scoping, the logging and the tests work the same
with Claude and with Ollama.
"""
import json
import uuid
from types import SimpleNamespace

import httpx


class OllamaUnavailable(Exception):
    """Ollama is not running / the model is not installed. The message tells the user what to do."""


# Looks like the Anthropic client (client.messages.create) but talks to a local Ollama server.
class OllamaClient:
    small_model = True            # runner.py is stricter with small models (fewer rows, must-use-tools nudge)

    def __init__(self, host: str, model: str, num_ctx: int = 8192, timeout: float = 300, http: httpx.Client | None = None):
        self.host, self.model, self.num_ctx = host.rstrip("/"), model, num_ctx
        self.http = http or httpx.Client(timeout=timeout)
        self.messages = SimpleNamespace(create=self._create)

    # ---------- request ----------
    # Convert our tool list (Anthropic format) to Ollama's function format.
    @staticmethod
    def _tools(tools) -> list[dict]:
        return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                  "parameters": t["input_schema"]}} for t in tools or []]

    # Convert the conversation (text, tool_use blocks, tool_result dicts) to Ollama's chat message format.
    @staticmethod
    def _convert(system: str, messages) -> list[dict]:
        out = [{"role": "system", "content": system}]
        names: dict[str, str] = {}                                     # tool_use id -> tool name
        for m in messages:
            role, content = m["role"], m["content"]
            if isinstance(content, str):
                out.append({"role": role, "content": content})
            elif role == "assistant":                                  # text + tool_use blocks
                calls = []
                for b in content:
                    if b.type == "tool_use":
                        names[b.id] = b.name
                        calls.append({"function": {"name": b.name, "arguments": b.input}})
                msg = {"role": "assistant", "content": "".join(b.text for b in content if b.type == "text")}
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
            else:                                                      # user message holding tool_result dicts
                for r in content:
                    out.append({"role": "tool", "tool_name": names.get(r["tool_use_id"], ""), "content": r["content"]})
        return out

    # ---------- call ----------
    # Send the request to Ollama /api/chat and translate the reply back into text / tool_use blocks.
    # Temperature 0.1 keeps answers stable; connection problems become OllamaUnavailable with a hint.
    def _create(self, *, model=None, max_tokens=1800, system="", tools=None, messages=None, **_):
        payload = {"model": self.model, "stream": False,
                   "messages": self._convert(system, messages or []), "tools": self._tools(tools),
                   "options": {"temperature": 0.1, "num_ctx": self.num_ctx, "num_predict": max_tokens}}
        try:
            r = self.http.post(f"{self.host}/api/chat", json=payload)
        except httpx.HTTPError:
            raise OllamaUnavailable(f"Cannot reach Ollama at {self.host}. Start Ollama, then run: ollama pull {self.model}")
        if r.status_code == 404:
            raise OllamaUnavailable(f"Ollama model '{self.model}' is not installed. Run: ollama pull {self.model}")
        r.raise_for_status()
        msg = r.json().get("message") or {}

        blocks = []
        if (msg.get("content") or "").strip():
            blocks.append(SimpleNamespace(type="text", text=msg["content"]))
        calls = msg.get("tool_calls") or []
        for c in calls:
            fn = c.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):                                  # some models send the arguments as a JSON string
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            blocks.append(SimpleNamespace(type="tool_use", id=f"call_{uuid.uuid4().hex[:12]}",
                                          name=fn.get("name", ""), input=args))
        return SimpleNamespace(stop_reason="tool_use" if calls else "end_turn", content=blocks)
