"""Fake LLM client for deterministic, offline testing."""
import json
from typing import Any

from lms.llm.base import LLMClient, LLMResponse, ToolCall


class FakeLLMClient(LLMClient):
    """Deterministic LLM for testing. Can be scripted or will follow simple heuristics."""

    def __init__(self, responses: list[LLMResponse] | None = None):
        self.scripted_responses: list[LLMResponse] = list(responses) if responses else []
        self.calls: list[dict[str, Any]] = []

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        system: str | None = None,
    ) -> LLMResponse:
        self.calls.append({"messages": messages, "tools": tools, "system": system})

        if self.scripted_responses:
            return self.scripted_responses.pop(0)

        # Inspect conversation
        last_msg = messages[-1] if messages else {"role": "user", "content": ""}
        role = last_msg.get("role", "user")
        content = str(last_msg.get("content", ""))

        # If previous message was a tool result, formulate a grounded answer
        if role == "tool" or any(m.get("role") == "tool" for m in messages):
            # Synthesize answer from tool outputs
            tool_outputs = [str(m.get("content", "")) for m in messages if m.get("role") == "tool"]
            text_summary = "Based on the library system data:\n" + "\n".join(tool_outputs)
            return LLMResponse(text=text_summary)

        # Look at user question
        q_lower = content.lower()

        # Heuristic 1: Knowledge/policy search -> search_library_knowledge
        if any(w in q_lower for w in ("policy", "rule", "faq", "guide", "summary", "how many days", "how much is fine")):
            if tools and any(t.get("name") == "search_library_knowledge" for t in tools):
                return LLMResponse(
                    text="Let me look up the knowledge base for you.",
                    tool_calls=[ToolCall(name="search_library_knowledge", arguments={"query": content}, call_id="call_rag_1")]
                )

        # Heuristic 2: Circulation write -> issue_book
        if "issue" in q_lower and "copy" in q_lower:
            if tools and any(t.get("name") == "issue_book" for t in tools):
                return LLMResponse(
                    text="I can help you issue that book. Let me prepare the action.",
                    tool_calls=[ToolCall(name="issue_book", arguments={"barcode": "CEN-0001-1", "roll_no": "R-CEN-001"}, call_id="call_issue_1")]
                )

        # Heuristic 3: Circulation write -> return_book
        if "return" in q_lower and ("copy" in q_lower or "book" in q_lower):
            if tools and any(t.get("name") == "return_book" for t in tools):
                return LLMResponse(
                    text="Processing book return.",
                    tool_calls=[ToolCall(name="return_book", arguments={"barcode": "CEN-0001-1"}, call_id="call_ret_1")]
                )

        # Heuristic 4: Catalog search -> get_book_details
        if any(w in q_lower for w in ("book", "author", "catalog", "search", "title", "isbn")):
            if tools and any(t.get("name") == "get_book_details" for t in tools):
                return LLMResponse(
                    text="Let me check the catalog records.",
                    tool_calls=[ToolCall(name="get_book_details", arguments={"query": content}, call_id="call_book_1")]
                )

        # Default plain answer
        return LLMResponse(text=f"I am the Library Assistant. You asked: {content}")
