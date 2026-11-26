"""
AI agent endpoints.

POST /agent/super/chat   superadmin only  -> answers about ALL organizations
POST /agent/org/chat     admin only       -> answers about the admin's OWN organization only
"""
from typing import Any, Optional

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import imports
from app.agents import actions, runner
from app.agents.gemini_client import GeminiUnavailable
from app.agents.ollama_client import OllamaUnavailable
from app.core.database import DB, AgentDB
from app.dependencies import CurrentUser, OrgAdminUser, SuperAdminUser
from app.models import AgentLog, User

router = APIRouter(prefix="/agent", tags=["AI Agents"])


# Body of a chat request. conversation_id lets the server continue the same conversation.
class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000, examples=["give me all employees present today from all organizations"])
    conversation_id: Optional[str] = Field(default=None, description="send the id from the previous answer to continue a conversation")
    upload_id: Optional[str] = Field(default=None, description="superadmin only: id of a file uploaded with POST /agent/super/upload")


# Answer of the assistant: text + the full data rows + optional chart/map + which tools were used.
class ChatOut(BaseModel):
    answer: str
    data: list[dict[str, Any]] = []
    chart: Optional[dict[str, Any]] = None     # bar-chart data (x labels, y_hours) when a tool produced one
    map: Optional[dict[str, Any]] = None       # office map data (locations + people) when the office_map tool ran
    conversation_id: str
    tools_used: list[str] = []
    accuracy: Optional[dict[str, Any]] = None  # {percent, level, reasons}: how well the answer is backed by real data


# Shared logic of both chat endpoints. LLM/network problems become 502/503 without leaking internal details.
def _chat(body: ChatIn, user, db, agent_db, upload_id: Optional[str] = None) -> ChatOut:
    try:
        result = runner.run_agent(agent_db=agent_db, log_db=db, user=user, message=body.message,
                                  conversation_id=body.conversation_id, upload_id=upload_id)
    except (runner.AgentNotConfigured, OllamaUnavailable, GeminiUnavailable) as e:
        raise HTTPException(status_code=503, detail=str(e))
    except HTTPException:
        raise
    except Exception:                                    # LLM/network problem: do not leak details
        raise HTTPException(status_code=502, detail="The AI service could not answer right now. Please try again.")
    return ChatOut(**result)


# POST /agent/super/chat - superadmin's assistant: can answer about ALL organizations.
@router.post("/super/chat", response_model=ChatOut, summary="Super admin agent (all organizations)")
def super_chat(body: ChatIn, user: SuperAdminUser, db: DB, agent_db: AgentDB):
    return _chat(body, user, db, agent_db, upload_id=body.upload_id)


# POST /agent/super/upload - superadmin attaches an Excel/CSV of attendance + shifts. The rows are only parsed and kept in memory;
# nothing is saved until the superadmin asks the assistant to import them AND confirms (see app/agents/actions.py).
@router.post("/super/upload", summary="Upload an attendance/shift sheet (superadmin)")
async def upload_sheet(user: SuperAdminUser, file: UploadFile = File(...)):
    content = await file.read(imports.MAX_BYTES + 1)
    try:
        rows = imports.read_table(content, file.filename or "")
    except imports.ImportFileError as e:
        raise HTTPException(status_code=400, detail=str(e))
    upload = actions.store_upload(user.id, file.filename or "upload", rows)
    return {"upload_id": upload.id, "filename": upload.filename, "rows": len(rows),
            "organizations": sorted({r["organization"] for r in rows if r["organization"]})}


# POST /agent/org/chat - organization admin's assistant: only the admin's OWN organization (scope forced from the login).
@router.post("/org/chat", response_model=ChatOut, summary="Organization admin agent (own organization only)")
def org_chat(body: ChatIn, user: OrgAdminUser, db: DB, agent_db: AgentDB):
    if user.organization_id is None:
        raise HTTPException(status_code=403, detail="This admin account is not linked to an organization")
    return _chat(body, user, db, agent_db)


# GET /agent/logs - admins see their organization's AI activity; superadmin sees all.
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


# What can I ask the AI? Grouped examples that the assistant page shows as clickable buttons.
_ORG_EXAMPLES = {
    "Find people": ["Where is Ali right now?", "Which employees are in the main office?", "Who is in the cafeteria?"],
    "Time and history": ["How much time did Ali spend in the development lab today?", "Show Ali's location history for the last 7 days",
                         "How long did employees spend in each location today?"],
    "Maps": ["Show me the office map", "Show Ali's current place on the map", "Show who is in the meeting room on the map"],
    "Charts and graphs": ["Show Ali's work hours for the last 14 days", "Was Ali present this week? Show a chart",
                          "Show Ali's attendance this month as a pie chart", "Show Ali's worked hours as a histogram",
                          "Show Ali's hours per day as a line graph", "Show headcount by department as a chart"],
    "Attendance and people": ["Who is present today?", "Who is late today?", "Show pending leave requests", "Headcount by department"],
}
_SUPER_EXAMPLES = {
    "Organizations": ["Compare all organizations", "How many employees does each organization have?"],
    "Create and import": ["I want to create a new organization", "Check if an organization named Nexa Software already exists",
                          "Check my attached sheet and load the attendance into the database"],
    "Locations": ["Where is Ali in Nexa Software right now?", "Show the office map of Green Valley Hospital",
                  "Which employees are in the main office of Crescent Textile Mills?"],
    "People": ["Headcount by department in every organization", "Who is absent today?"],
}


# GET /agent/examples - suggested questions for the signed-in role.
@router.get("/examples")
def agent_examples(user: CurrentUser):
    """Questions the assistant can answer for the signed-in role (shown as suggestion buttons)."""
    if user.role not in ("superadmin", "admin"):
        raise HTTPException(403, "The assistant is for administrators")
    return _SUPER_EXAMPLES if user.role == "superadmin" else _ORG_EXAMPLES
