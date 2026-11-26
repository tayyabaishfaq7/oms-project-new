"""Test setup: a throw-away SQLite database, demo data seeded once, and a fake LLM (no API key, no internet)."""
import os
from pathlib import Path
from types import SimpleNamespace

# Must be set BEFORE the app is imported (the engine is created at import time).
DB_FILE = Path(__file__).parent / "test_oms.db"
if DB_FILE.exists():
    DB_FILE.unlink()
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


@pytest.fixture()
def db(client):
    with SessionLocal() as s:
        yield s


def login(client, username, password):
    r = client.post("/auth/login", data={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def super_headers(client):
    return login(client, "superadmin", "superadmin123")


@pytest.fixture(scope="session")
def admin_headers(client):
    """Organization admin fixtures; username login exercises legacy compatibility."""
    return {u: login(client, u, "admin123") for u in ("ayesha.siddiqui", "ceo.nx", "ceo.gv", "ceo.ct", "ceo.ae")}


# ---------------- fake LLM ----------------
def tool_call(name, arguments, call_id="toolu_1"):
    return SimpleNamespace(stop_reason="tool_use", content=[SimpleNamespace(type="tool_use", id=call_id, name=name, input=arguments)])


def final(text):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


class FakeClient:
    """Plays a fixed script of model replies and records what the server sent (system prompt, tools, results)."""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


@pytest.fixture()
def fake_llm(monkeypatch):
    def install(script):
        fc = FakeClient(script)
        monkeypatch.setattr(runner, "make_client", lambda: fc)
        return fc
    return install
