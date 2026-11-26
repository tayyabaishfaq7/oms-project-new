"""One bounded tool-calling engine with role-specific tools and a single provider interface."""
import json
import uuid

from sqlalchemy.orm import Session

from lms.agents.accuracy import score_answer
from lms.agents.tools import execute_tool, tool_definitions
from lms.config import settings
from lms.core.deps import Ctx
from lms.llm.base import get_llm
from lms.models import AgentLog


def run_agent(db: Session, ctx: Ctx, question: str, conversation_id: str | None = None,
              provider: str | None = None) -> dict:
    """Run the same agent loop for all roles; scope and write confirmation remain server-controlled."""
    conversation_id = conversation_id or str(uuid.uuid4())
    tools = tool_definitions(ctx)
    client = get_llm(provider)
    messages = [{"role": "user", "content": question}]
    evidence: list[str] = []
    calls: list[dict] = []
    confirmations: list[dict] = []
    answer = ""
    system = (
        f"You are the library assistant for role={ctx.role} and library_id={ctx.library_id}. "
        "Only answer from tool evidence or general guidance clearly labelled as such. "
        "Never invent inventory, member, loan, or fine facts. For a write, request a registered "
        "confirmation-gated tool and tell the user that it will not execute until they confirm."
    )
    for _ in range(settings.agent_max_steps):
        response = client.generate(messages, tools=tools, system=system)
        if not response.tool_calls:
            answer = response.text
            break
        assistant_calls = [
            {"name": call.name, "arguments": call.arguments, "call_id": call.call_id}
            for call in response.tool_calls
        ]
        messages.append({"role": "assistant", "content": response.text, "tool_calls": assistant_calls})
        for call in response.tool_calls:
            result = execute_tool(db, ctx, conversation_id, call.name, call.arguments)
            calls.append({"name": call.name, "arguments": call.arguments})
            if result.get("confirmation_required"):
                confirmations.append(result)
            evidence.append(json.dumps(result, ensure_ascii=False, default=str))
            messages.append({"role": "tool", "name": call.name, "tool_call_id": call.call_id,
                             "content": json.dumps(result, ensure_ascii=False, default=str)})
    else:
        answer = "I reached the assistant's tool-call limit. Please narrow the question and try again."
    if not answer:
        answer = "I couldn't find enough information to answer that. Please try a more specific question."
    accuracy = score_answer(answer, evidence)
    db.add(AgentLog(
        library_id=ctx.library_id, user_id=ctx.user_id, role=ctx.role, conversation_id=conversation_id,
        question=question, tools_json=json.dumps(calls), answer=answer, accuracy=accuracy,
    ))
    db.commit()
    return {"conversation_id": conversation_id, "answer": answer, "accuracy": accuracy,
            "tools": calls, "confirmations": confirmations}
