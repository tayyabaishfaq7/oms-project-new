"""Test setup: a throw-away SQLite database, demo data seeded once, and a fake LLM (no API key, no internet)."""
import os
from pathlib import Path
from types import SimpleNamespace

# Must be set BEFORE the app is imported (the engine is created at import time).
# Every test run uses its own throw-away SQLite file, deleted at the start and the end (the real PostgreSQL database is never touched).
DB_FILE = Path(__file__).parent / "test_oms.db"
if DB_FILE.exists():
    DB_FILE.unlink()
# Fake settings. They must be set BEFORE `app` is imported because the database engine is created at import time.
# (SEED_DEMO_DATA / SEED_RESET are legacy names the app no longer reads; the demo data is created in the `client` fixture below.)
os.environ.update({
    "DATABASE_URL": f"sqlite:///{DB_FILE}", "AGENT_DATABASE_URL": "", "SEED_DEMO_DATA": "true", "SEED_RESET": "false",
    "SUPERADMIN_EMAIL": "superadmin@example.com", "SUPERADMIN_PASSWORD": "superadmin123",
    "SUPERADMIN_USERNAME": "superadmin", "ANTHROPIC_API_KEY": "test-key",
    "GEMINI_API_KEY": "",
    "SECRET_KEY": "test-secret-key-for-oms-pytest-only-32-bytes", "TIMEZONE": "Asia/Karachi",
})

import pytest
from fastapi.testclient import TestClient

from app.agents import runner
from app.core.database import SessionLocal, engine
from app.main import app


# `client`: starts the app once for the whole test run (runs migrations) and seeds the 5 demo organizations.
@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        from app.seed import seed_demo_data
        with SessionLocal() as session:
            seed_demo_data(session)
        yield c
    engine.dispose()
    if DB_FILE.exists():
        DB_FILE.unlink()


# `db`: a direct database session for tests that want to inspect or prepare data.
@pytest.fixture()
def db(client):
    with SessionLocal() as s:
        yield s


# Helper: log in through the real /auth/login endpoint and return the Authorization header.
def login(client, username, password):
    r = client.post("/auth/login", data={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# `super_headers`: ready-to-use auth header of the superadmin.
@pytest.fixture(scope="session")
def super_headers(client):
    return login(client, "superadmin", "superadmin123")


# `admin_headers`: auth headers of the 5 organization admins (logged in with the legacy username field).
@pytest.fixture(scope="session")
def admin_headers(client):
    """Organization admin fixtures; username login exercises legacy compatibility."""
    return {u: login(client, u, "admin123") for u in ("ayesha.siddiqui", "ceo.nx", "ceo.gv", "ceo.ct", "ceo.ae")}


# The AI is replaced by a script of canned replies, so tests need no API key, no internet and are deterministic.
# ---------------- fake LLM ----------------
# Build a fake model reply that asks the server to run a tool.
def tool_call(name, arguments, call_id="toolu_1"):
    return SimpleNamespace(stop_reason="tool_use", content=[SimpleNamespace(type="tool_use", id=call_id, name=name, input=arguments)])


# Build a fake model reply that is the final text answer.
def final(text):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


# Plays the scripted replies in order and records every request the server sent (system prompt, tools, tool results).
class FakeClient:
    """Plays a fixed script of model replies and records what the server sent (system prompt, tools, results)."""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


# `fake_llm`: install([...replies]) swaps the real LLM client for a FakeClient.
@pytest.fixture()
def fake_llm(monkeypatch):
    def install(script):
        fc = FakeClient(script)
        monkeypatch.setattr(runner, "make_client", lambda: fc)
        return fc
    return install
