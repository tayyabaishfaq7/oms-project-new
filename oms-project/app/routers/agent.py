"""
AI agent endpoints.

POST /agent/super/chat   superadmin only  -> answers about ALL organizations
POST /agent/org/chat     admin only       -> answers about the admin's OWN organization only
"""
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agents import runner
from app.agents.gemini_client import GeminiUnavailable
from app.agents.ollama_client import OllamaUnavailable
from app.core.database import DB, AgentDB
from app.dependencies import CurrentUser, OrgAdminUser, SuperAdminUser
from app.models import AgentLog, User

router = APIRouter(prefix="/agent", tags=["AI Agents"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000, examples=["give me all employees present today from all organizations"])
    conversation_id: Optional[str] = Field(default=None, description="send the id from the previous answer to continue a conversation")


class ChatOut(BaseModel):
    answer: str
    data: list[dict[str, Any]] = []
    conversation_id: str
    tools_used: list[str] = []


def _chat(body: ChatIn, user, db, agent_db) -> ChatOut:
    try:
        result = runner.run_agent(agent_db=agent_db, log_db=db, user=user, message=body.message,
                                  conversation_id=body.conversation_id)
    except (runner.AgentNotConfigured, OllamaUnavailable, GeminiUnavailable) as e:
        raise HTTPException(status_code=503, detail=str(e))
    except HTTPException:
        raise
    except Exception:                                    # LLM/network problem: do not leak details
        raise HTTPException(status_code=502, detail="The AI service could not answer right now. Please try again.")
    return ChatOut(**result)


@router.post("/super/chat", response_model=ChatOut, summary="Super admin agent (all organizations)")
def super_chat(body: ChatIn, user: SuperAdminUser, db: DB, agent_db: AgentDB):
    return _chat(body, user, db, agent_db)


@router.post("/org/chat", response_model=ChatOut, summary="Organization admin agent (own organization only)")
def org_chat(body: ChatIn, user: OrgAdminUser, db: DB, agent_db: AgentDB):
    if user.organization_id is None:
        raise HTTPException(status_code=403, detail="This admin account is not linked to an organization")
    return _chat(body, user, db, agent_db)


@router.get("/logs", summary="Agent activity log (organization admins or superadmin)")
def list_agent_logs(
    db: DB,
    user: CurrentUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    query = select(AgentLog, User.username).join(User, User.id == AgentLog.user_id)
    if user.role == "superadmin":
        pass
    elif user.role == "admin" and user.organization_id is not None:
        query = query.where(AgentLog.organization_id == user.organization_id)
    else:
        raise HTTPException(status_code=403, detail="Agent activity is available to administrators only")

    rows = db.execute(
        query.order_by(AgentLog.created_at.desc(), AgentLog.id.desc()).offset(offset).limit(limit)
    ).all()
    return [
        {
            "id": log.id,
            "user_id": log.user_id,
            "username": username,
            "role": log.role,
            "agent": log.agent,
            "organization_id": log.organization_id,
            "tool": log.tool,
            "arguments": log.arguments,
            "row_count": log.row_count,
            "error": log.error,
            "created_at": log.created_at,
        }
        for log, username in rows
    ]
