"""Gemini provider: tested against a SIMULATED Gemini server (httpx MockTransport), so no real key is needed."""
import json

import httpx
import pytest
from sqlalchemy import select

from app import models as m
from app.agents import runner
from app.agents.gemini_client import GeminiClient


# Helper: build a fake Gemini HTTP response (text and/or function calls).
def reply(text="", calls=None, signature=None):
    parts = [{"text": text}] if text else []
    for name, args in calls or []:
        p = {"functionCall": {"name": name, "args": args}}
        if signature:
            p["thoughtSignature"] = signature
        parts.append(p)
    return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": parts}}]})


@pytest.fixture()
# Fixture: replaces the network with a simulated Gemini server.
def gemini(monkeypatch):
    def install(replies):
        seen, queue = [], list(replies)

        def handler(request: httpx.Request):
            seen.append({"url": str(request.url), "key": request.headers.get("x-goog-api-key"), "body": json.loads(request.content)})
            return queue.pop(0)

        http = httpx.Client(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(runner, "make_client", lambda: GeminiClient("test-key", "gemini-test", http=http))
        return seen
    return install


# The Gemini adapter translates tool calls correctly and the organization scope is still enforced.
def test_tool_loop_translation_and_scope(client, admin_headers, gemini, db):
    u = db.scalar(select(m.User).where(m.User.username == "ceo.nx"))
    mine = db.get(m.Organization, u.organization_id)
    other = db.scalar(select(m.Organization).where(m.Organization.id != mine.id))
    seen = gemini([
        reply(calls=[("list_employees", {"department": "Engineering", "organization": other.name, "organization_id": other.id})], signature="SIG1"),
        reply("Here are the Engineering employees."),
    ])
    r = client.post("/agent/org/chat", headers=admin_headers["ceo.nx"], json={"message": "show engineering employees"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"] == "Here are the Engineering employees." and body["tools_used"] == ["list_employees"]
    assert body["data"] and {row["organization"] for row in body["data"]} == {mine.name}      # injected org ignored

    first, second = seen
    assert first["url"].endswith("/models/gemini-test:generateContent") and first["key"] == "test-key"
    assert "key=" not in first["url"]                                                         # key is never in the URL
    assert mine.name in first["body"]["systemInstruction"]["parts"][0]["text"]
    decls = first["body"]["tools"][0]["functionDeclarations"]
    names = [d["name"] for d in decls]
    assert "list_employees" in names and "list_organizations" not in names                    # org agent: no super tool
    assert all("organization" not in d.get("parameters", {}).get("properties", {}) for d in decls)
    assert all("additionalProperties" not in json.dumps(d) for d in decls)
    # second request: model's function call (with its thought signature) + our function response
    model_turn, result_turn = second["body"]["contents"][1], second["body"]["contents"][2]
    assert model_turn["role"] == "model" and model_turn["parts"][0]["functionCall"]["name"] == "list_employees"
    assert model_turn["parts"][0]["thoughtSignature"] == "SIG1"
    fr = result_turn["parts"][0]["functionResponse"]
    assert result_turn["role"] == "user" and fr["name"] == "list_employees"
    assert fr["response"]["ignored_arguments"] == ["organization", "organization_id"]


# The superadmin agent still returns all rows through Gemini.
def test_super_agent_gets_all_rows(client, super_headers, gemini):
    seen = gemini([reply(calls=[("list_employees", {})]), reply("done")])
    r = client.post("/agent/super/chat", headers=super_headers, json={"message": "all employees"})
    assert r.status_code == 200 and len(r.json()["data"]) > 40
    assert len(seen[1]["body"]["contents"][2]["parts"][0]["functionResponse"]["response"]["rows"]) > 40


@pytest.mark.parametrize("status,text", [(403, "API key"), (400, "API key"), (404, "not found"), (429, "quota")])
# Bad key / unknown model / quota errors become clear 503 messages.
def test_gemini_errors_give_clear_503(client, admin_headers, gemini, status, text):
    gemini([httpx.Response(status, json={"error": {"message": "API key not valid. Please pass a valid API key."}})])
    r = client.post("/agent/org/chat", headers=admin_headers["ceo.nx"], json={"message": "hi"})
    assert r.status_code == 503 and text in r.json()["detail"]


# Network failure becomes a 503 with a helpful message.
def test_gemini_unreachable_gives_503(client, admin_headers, monkeypatch):
    def boom(request):
        raise httpx.ConnectError("refused")
    http = httpx.Client(transport=httpx.MockTransport(boom))
    monkeypatch.setattr(runner, "make_client", lambda: GeminiClient("k", "gemini-test", http=http))
    r = client.post("/agent/org/chat", headers=admin_headers["ceo.nx"], json={"message": "hi"})
    assert r.status_code == 503 and "Gemini" in r.json()["detail"]


# LLM_PROVIDER=auto picks Gemini when only a Gemini key is set.
def test_provider_selection_gemini(monkeypatch):
    monkeypatch.setattr(runner, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(runner, "GEMINI_API_KEY", "g-test")
    monkeypatch.setattr(runner, "LLM_PROVIDER", "auto")
    assert isinstance(runner.make_client(), GeminiClient)                    # only a Gemini key -> Gemini
    monkeypatch.setattr(runner, "LLM_PROVIDER", "gemini")
    assert isinstance(runner.make_client(), GeminiClient)
    monkeypatch.setattr(runner, "GEMINI_API_KEY", "")
    with pytest.raises(runner.AgentNotConfigured):
        runner.make_client()
