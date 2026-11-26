"""
Runs one chat turn of an agent:  question -> LLM (Anthropic, tool calling) -> tools -> ... -> final answer.

Only this module talks to the LLM. The LLM can only call the tools in app/agents/tools.py, and the scope
(which organization) is built from the logged-in user BEFORE the model is called.
"""
import json
import uuid
from collections import OrderedDict
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agents import actions, prompts
from app.agents.accuracy import score_answer
from app.agents.tools import Scope, run_tool, today_local, tool_specs
from app.agents.gemini_client import GeminiClient
from app.agents.ollama_client import OllamaClient, OllamaUnavailable
from app.core.config import (AGENT_MAX_ROWS, AGENT_MAX_STEPS, ANTHROPIC_API_KEY, GEMINI_API_KEY, GEMINI_MODEL, LLM_MODEL, LLM_PROVIDER, OLLAMA_HOST,
                             OLLAMA_MODEL, OLLAMA_MODEL_ROWS, OLLAMA_NUM_CTX, TIMEZONE)
from app.models import AgentLog, Organization, User


class AgentNotConfigured(Exception):
    """No usable LLM: key missing, unknown provider, or Ollama not running. The message says what to do."""


def make_client():
    """Create the LLM client: Claude (Anthropic API), Gemini (Google AI Studio) or a local Ollama model. (Tests replace this function.)"""
    provider = LLM_PROVIDER
    if provider == "auto":
        provider = "anthropic" if ANTHROPIC_API_KEY else "gemini" if GEMINI_API_KEY else "ollama"
    if provider == "ollama":
        return OllamaClient(OLLAMA_HOST, OLLAMA_MODEL, num_ctx=OLLAMA_NUM_CTX)
    if provider == "anthropic":
        if not ANTHROPIC_API_KEY:
            raise AgentNotConfigured("ANTHROPIC_API_KEY is not set on the server (or set LLM_PROVIDER=ollama).")
        import anthropic
        return anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    if provider == "gemini":
        if not GEMINI_API_KEY:
            raise AgentNotConfigured("GEMINI_API_KEY is not set on the server (or set LLM_PROVIDER=ollama).")
        return GeminiClient(GEMINI_API_KEY, GEMINI_MODEL)
    raise AgentNotConfigured(f"Unknown LLM_PROVIDER '{provider}'. Use auto, ollama, anthropic or gemini.")


def _for_model(out: dict, cap: int) -> str:
    """JSON the model sees: nulls removed (saves tokens) and, for small models, only the first `cap` rows.
    The user still gets ALL rows in the `data` field of the answer."""
    out = dict(out)
    out.pop("chart", None)                      # chart/map data is for the browser, the model does not need it
    out.pop("map", None)
    rows = out.get("rows")
    if isinstance(rows, list):
        out["rows"] = [{k: v for k, v in r.items() if v is not None} for r in rows[:cap]]
        if len(rows) > cap:
            out["note"] = (f"Only the first {cap} of {len(rows)} rows are shown to you. The complete list is sent to the "
                           f"user separately. Tell the user the total ({len(rows)}) and show the rows you have.")
    return json.dumps(out, default=str, separators=(",", ":"))


# ---- conversation memory (in this server process only; fine for 1 ECS task, use Redis/DB for several) ----
_CONVERSATIONS: "OrderedDict[str, dict]" = OrderedDict()
_MAX_CONVERSATIONS, _MAX_MESSAGES = 200, 20


# Returns (conversation_id, earlier messages). A conversation id that belongs to another user/agent is silently ignored
# and a fresh conversation is started (so nobody can read someone else's chat).
def _load_history(conversation_id: Optional[str], user_id: int, agent: str) -> tuple[str, list]:
    c = _CONVERSATIONS.get(conversation_id) if conversation_id else None
    if c and c["user_id"] == user_id and c["agent"] == agent:       # someone else's id is silently ignored
        return conversation_id, list(c["messages"])
    return uuid.uuid4().hex, []


# Keeps the last 20 messages of a conversation and at most 200 conversations in memory (oldest are dropped first).
def _save_history(conversation_id: str, user_id: int, agent: str, messages: list) -> None:
    _CONVERSATIONS[conversation_id] = {"user_id": user_id, "agent": agent, "messages": messages[-_MAX_MESSAGES:]}
    _CONVERSATIONS.move_to_end(conversation_id)
    while len(_CONVERSATIONS) > _MAX_CONVERSATIONS:
        _CONVERSATIONS.popitem(last=False)


# WHO is asking and WHICH data they may see. Built from the logged-in user before the model is called;
# the model can never change it.
def build_scope(user: User) -> Scope:
    return Scope(user_id=user.id, role=user.role, organization_id=user.organization_id)


# Choose the superadmin or organization-admin prompt and fill in today's date, timezone and organization name.
def build_system_prompt(scope: Scope, org_name: Optional[str]) -> str:
    template = prompts.SUPER_AGENT_PROMPT if scope.is_super else prompts.ORG_AGENT_PROMPT
    return template.replace("{today}", today_local().isoformat()).replace("{timezone}", TIMEZONE).replace("{org_name}", org_name or "")


# Add one row to agent_logs (who asked, which tool, which arguments, how many rows). Committed by run_agent at the end.
def _log(log_db: Session, scope: Scope, tool: str, arguments: Any, row_count: Optional[int] = None, error: Optional[str] = None):
    log_db.add(AgentLog(user_id=scope.user_id, role=scope.role, agent=scope.kind, organization_id=scope.organization_id,
                        tool=tool, arguments=json.dumps(arguments, default=str)[:2000], row_count=row_count,
                        error=(error or None) and error[:300]))


# ONE chat turn: question -> model -> (tools -> model)* -> final answer. Returns answer + rows + chart/map + tools used.
def run_agent(*, agent_db: Session, log_db: Session, user: User, message: str,
              conversation_id: Optional[str] = None, client=None, upload_id: Optional[str] = None) -> dict:
    scope = build_scope(user)
    org_name = None
    if not scope.is_super:
        org = log_db.get(Organization, scope.organization_id)
        org_name = org.name if org else "your organization"
    # Rules + scope for the model. The organization filter itself is enforced in tools.py, not by this prompt.
    system = build_system_prompt(scope, org_name)
    # Tools the model is allowed to call (organization admins get tools without an organization parameter).
    tools = tool_specs(scope) + actions.action_specs(scope)          # + the writing tools (superadmin only, confirmation required)
    client = client or make_client()
    # Small local models (Ollama) get fewer rows and a stricter 'you must call a tool' reminder.
    small = bool(getattr(client, "small_model", False))
    row_cap = OLLAMA_MODEL_ROWS if small else AGENT_MAX_ROWS

    conversation_id, history = _load_history(conversation_id, user.id, scope.kind)
    # Earlier questions/answers of this conversation + the new question.
    # A file attached in the chat: tell the model its id (only the owner of the file can use it, see actions.get_upload).
    if upload_id and scope.is_super:
        upload = actions.get_upload(upload_id, user.id)
        if upload:
            message = f"{message}\n\n[Attached file: {upload.filename}, upload_id={upload.id}, {len(upload.rows)} rows]"
    messages = history + [{"role": "user", "content": message}]
    _log(log_db, scope, "chat", {"message": message[:300]})

    # What is collected while tools run: full rows (for the table under the answer), chart, map, names of tools used.
    data: list = []
    chart = None                                  # chart-ready data from a tool (e.g. time per location)
    office = None                                 # map data from the office_map tool
    tools_used: list[str] = []
    outputs: list[dict] = []                      # every tool result of this turn (used for the accuracy score)
    step_limit_hit = False
    answer = ""
    nudged = False
    # Tool-calling loop. Ask the model; if it asks for tools run them and show it the results; repeat until it answers
    # in plain text (at most AGENT_MAX_STEPS rounds so it can never loop forever).
    for _ in range(AGENT_MAX_STEPS):
        resp = client.messages.create(model=LLM_MODEL, max_tokens=1800, system=system, tools=tools, messages=messages)
        # No tool requested = the model wrote its final answer.
        if resp.stop_reason != "tool_use":
            text_out = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
            # Small models sometimes answer from 'memory'. Force exactly one retry that must use a tool.
            if small and not tools_used and not nudged:
                # Small models sometimes answer from "memory". Force one retry that must use a tool.
                nudged = True
                messages.append({"role": "assistant", "content": text_out or "..."})
                messages.append({"role": "user", "content": "Reminder: you must call one of the tools to get real data "
                                 "before answering. Do not guess. Call the right tool now."})
                continue
            answer = text_out
            break
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if getattr(block, "type", "") != "tool_use":
                continue
            # Run the requested tool in OUR code (read-only, organization scope enforced inside run_tool).
            # Writing tools get the normal (write) session; everything else uses the read-only session.
            if block.name in actions.ACTION_NAMES:
                out = actions.run_action(log_db, scope, user, block.name, block.input)
            else:
                out = run_tool(agent_db, scope, block.name, block.input)
            outputs.append(out)
            tools_used.append(block.name)
            _log(log_db, scope, block.name, block.input, row_count=out.get("count"), error=out.get("error"))
            if out.get("rows"):
                data = out["rows"]
            if out.get("chart"):
                chart = out["chart"]
            if out.get("map"):
                office = out["map"]
            # Give the model a shortened copy of the result (see _for_model); the user still gets all rows.
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": _for_model(out, row_cap),
                            **({"is_error": True} if out.get("error") else {})})
        messages.append({"role": "user", "content": results})
    # Reached only when the loop ended without a final answer (step limit hit).
    else:
        step_limit_hit = True
        answer = "I could not finish this in a few steps. Please ask a narrower question (for example one department)."

    # Save all agent_logs rows of this turn.
    log_db.commit()
    # Writing requests registered in this turn can be confirmed from the NEXT turn on (see actions.needs_confirmation).
    actions.end_turn(user.id)
    # Keep only the plain question/answer text for follow-up questions (no tool data is carried over).
    kept = [m for m in history] + [{"role": "user", "content": message}, {"role": "assistant", "content": answer or "..."}]
    _save_history(conversation_id, user.id, scope.kind, kept)
    # How well is the answer backed by real data? (calculated by the server, see app/agents/accuracy.py)
    accuracy = score_answer(answer=answer, outputs=outputs, tools_used=tools_used, step_limit_hit=step_limit_hit, nudged=nudged, small_model=small)
    return {"answer": answer or "No answer was produced.", "data": data, "chart": chart, "map": office, "conversation_id": conversation_id,
            "tools_used": tools_used, "accuracy": accuracy}
