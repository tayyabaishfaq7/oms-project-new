"""Ollama provider: tested against a SIMULATED Ollama server (httpx MockTransport), so no real model is needed."""
import json

import httpx
import pytest
from sqlalchemy import select

from app import models as m
from app.agents import runner
from app.agents.ollama_client import OllamaClient


# Helper: build a fake Ollama /api/chat response.
def ollama_reply(content="", tool_calls=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = [{"function": {"name": n, "arguments": a}} for n, a in tool_calls]
    return httpx.Response(200, json={"message": msg, "done": True})


@pytest.fixture()
# Fixture: simulated Ollama server that records the requests it received.
def ollama(monkeypatch):
    """install([replies]) -> (list of request payloads Ollama received). Replies are httpx.Response objects."""
    def install(replies):
        seen, queue = [], list(replies)

        def handler(request: httpx.Request):
            seen.append(json.loads(request.content))
            return queue.pop(0)

        http = httpx.Client(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(runner, "make_client", lambda: OllamaClient("http://ollama.test", "qwen2.5:7b", http=http))
        return seen
    return install


def org_of(db, username):
    u = db.scalar(select(m.User).where(m.User.username == username))
    return db.get(m.Organization, u.organization_id)


# The Ollama adapter translates tool calls correctly and the organization scope is still enforced.
def test_tool_loop_translation_and_scope(client, admin_headers, ollama, db):
    mine = org_of(db, "ceo.nx")
    other = db.scalar(select(m.Organization).where(m.Organization.id != mine.id))
    seen = ollama([
        ollama_reply(tool_calls=[("list_employees", {"department": "Engineering", "organization": other.name, "organization_id": other.id})]),
        ollama_reply("Here are the Engineering employees."),
    ])
    r = client.post("/agent/org/chat", headers=admin_headers["ceo.nx"], json={"message": "show engineering employees"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"] == "Here are the Engineering employees."
    assert body["tools_used"] == ["list_employees"]
    assert body["data"] and {row["organization"] for row in body["data"]} == {mine.name}     # injected org ignored

    first, second = seen
    assert first["model"] == "qwen2.5:7b" and first["stream"] is False
    assert first["options"]["num_ctx"] >= 4096
    assert first["messages"][0]["role"] == "system" and mine.name in first["messages"][0]["content"]
    assert first["messages"][1] == {"role": "user", "content": "show engineering employees"}
    names = [t["function"]["name"] for t in first["tools"]]
    assert "list_employees" in names and "list_organizations" not in names                  # org agent: no super tool
    assert all("organization" not in t["function"]["parameters"]["properties"] for t in first["tools"])
    # second request: assistant tool call + tool result are sent back in Ollama's format
    assistant = second["messages"][2]
    assert assistant["role"] == "assistant" and assistant["tool_calls"][0]["function"]["name"] == "list_employees"
    tool_msg = second["messages"][3]
    assert tool_msg["role"] == "tool" and tool_msg["tool_name"] == "list_employees"
    result = json.loads(tool_msg["content"])
    assert result["ignored_arguments"] == ["organization", "organization_id"]


# A small model is shown only a few rows, but the user still receives the complete data.
def test_small_model_sees_only_a_few_rows_but_user_gets_all(client, super_headers, ollama):
    seen = ollama([ollama_reply(tool_calls=[("list_employees", {})]), ollama_reply("done")])
    r = client.post("/agent/super/chat", headers=super_headers, json={"message": "all employees"})
    shown = json.loads(seen[1]["messages"][-1]["content"])
    assert len(shown["rows"]) == 40 and "note" in shown
    assert len(r.json()["data"]) > 40                                                       # full list still returned


# If a small model answers without calling a tool it is sent back once to use a tool.
def test_nudge_when_model_answers_without_tool(client, admin_headers, ollama):
    seen = ollama([
        ollama_reply("There are about 50 employees."),                       # guessed, no tool
        ollama_reply(tool_calls=[("org_summary", {})]),
        ollama_reply("Your organization has the employees listed."),
    ])
    r = client.post("/agent/org/chat", headers=admin_headers["ceo.gv"], json={"message": "how many employees?"})
    assert r.status_code == 200
    assert r.json()["tools_used"] == ["org_summary"] and "listed" in r.json()["answer"]
    assert len(seen) == 3
    assert "must call one of the tools" in seen[1]["messages"][-1]["content"]


# Ollama not running -> 503 with instructions.
def test_ollama_not_running_gives_503(client, admin_headers, monkeypatch):
    def boom(request):
        raise httpx.ConnectError("refused")
    http = httpx.Client(transport=httpx.MockTransport(boom))
    monkeypatch.setattr(runner, "make_client", lambda: OllamaClient("http://ollama.test", "qwen2.5:7b", http=http))
    r = client.post("/agent/org/chat", headers=admin_headers["ceo.nx"], json={"message": "hi"})
    assert r.status_code == 503 and "Ollama" in r.json()["detail"]


# Missing model -> 503 telling the user to run `ollama pull`.
def test_model_not_installed_gives_503_with_pull_hint(client, admin_headers, ollama):
    ollama([httpx.Response(404, json={"error": "model not found"})])
    r = client.post("/agent/org/chat", headers=admin_headers["ceo.nx"], json={"message": "hi"})
    assert r.status_code == 503 and "ollama pull qwen2.5:7b" in r.json()["detail"]


# LLM_PROVIDER selects the right client (ollama / anthropic / gemini / auto).
def test_provider_selection(monkeypatch):
    monkeypatch.setattr(runner, "LLM_PROVIDER", "auto")
    monkeypatch.setattr(runner, "ANTHROPIC_API_KEY", "")
    assert isinstance(runner.make_client(), OllamaClient)                    # no key -> local Ollama
    monkeypatch.setattr(runner, "ANTHROPIC_API_KEY", "sk-test")
    assert not isinstance(runner.make_client(), OllamaClient)                # key -> Claude
    monkeypatch.setattr(runner, "LLM_PROVIDER", "ollama")
    assert isinstance(runner.make_client(), OllamaClient)                    # forced Ollama even with a key
    monkeypatch.setattr(runner, "LLM_PROVIDER", "nonsense")
    with pytest.raises(runner.AgentNotConfigured):
        runner.make_client()
