"""
ACTION TOOLS of the SUPERADMIN assistant  (the only tools that WRITE data)

All other agent tools are read-only (app/agents/tools.py). These four are different, so they have extra safety:

  check_organization_name   read-only: does an organization with this (or a very similar) name already exist?
  create_organization       creates an organization + its first admin account
  preview_upload            validates an uploaded Excel/CSV of attendance + shifts and shows what WOULD be saved
  import_upload             saves that file's attendance rows / shifts into the database

SAFETY RULES (enforced in code here, not just in the prompt)
  1. Superadmin only. The organization admin's assistant never even sees these tools.
  2. HUMAN CONFIRMATION: a writing tool does NOT write the first time it is called. It only registers the request and answers
     'needs_confirmation'. It writes only when the SAME request is repeated in a LATER chat turn (= after the human answered).
     The model cannot skip this by calling the tool twice in one turn.
  3. import_upload needs preview_upload first, and the file is checked again right before saving.
  4. Every write is recorded in the audit log (who, what, which organization) and the tool call in agent_logs.

Uploaded files and pending confirmations live in this server process's memory (fine for ONE ECS task; use a database or Redis
if you run several tasks).
"""
import difflib
import re
import secrets
import time as _time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import imports
from app.account_helpers import create_organization_with_admin
from app.agents.tools import Scope, ToolError
from app.models import Employee, Organization, User

UPLOAD_TTL = 3600            # an uploaded file is forgotten after 1 hour
MAX_UPLOADS = 20             # at most this many files are kept in memory
CONFIRM_TTL = 1800           # a pending confirmation expires after 30 minutes


# ----------------------------------------------------------------------------------------------
# uploaded files (kept in memory until they are imported or expire)
# ----------------------------------------------------------------------------------------------
@dataclass
class Upload:
    id: str
    user_id: int
    filename: str
    rows: list[dict]
    created: float = field(default_factory=_time.time)
    previewed: bool = False


_uploads: "OrderedDict[str, Upload]" = OrderedDict()


def store_upload(user_id: int, filename: str, rows: list[dict]) -> Upload:
    """Keep the parsed rows in memory and return a handle (upload_id) that the chat can refer to."""
    _purge()
    upload = Upload(id=secrets.token_hex(8), user_id=user_id, filename=filename, rows=rows)
    _uploads[upload.id] = upload
    while len(_uploads) > MAX_UPLOADS:
        _uploads.popitem(last=False)                      # forget the oldest file
    return upload


def get_upload(upload_id: Optional[str], user_id: int) -> Optional[Upload]:
    """The upload, but only for the user who uploaded it (someone else's id looks like 'not found')."""
    _purge()
    upload = _uploads.get(upload_id or "")
    return upload if upload and upload.user_id == user_id else None


def _purge() -> None:
    now = _time.time()
    for key in [k for k, u in _uploads.items() if now - u.created > UPLOAD_TTL]:
        del _uploads[key]
    for key in [k for k, v in _pending.items() if now - v["at"] > CONFIRM_TTL]:
        del _pending[key]


# ----------------------------------------------------------------------------------------------
# human confirmation across chat turns
# ----------------------------------------------------------------------------------------------
_pending: dict[tuple[int, str], dict] = {}


def needs_confirmation(user_id: int, fingerprint: str) -> bool:
    """True  = the request is new: STOP and let the human confirm first (it is registered now).
       False = the same request was registered in an earlier turn and the human has answered since: go ahead (used up once)."""
    _purge()
    key = (user_id, fingerprint)
    entry = _pending.get(key)
    if entry and entry["ready"]:
        del _pending[key]
        return False
    _pending[key] = {"ready": False, "at": _time.time()}
    return True


def end_turn(user_id: int) -> None:
    """Called when a chat turn is over: requests registered during it become confirmable in the NEXT turn."""
    for (uid, _), entry in _pending.items():
        if uid == user_id:
            entry["ready"] = True


# ----------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------
def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _similar_names(db: Session, name: str) -> tuple[list[str], list[str]]:
    """(exact matches, similar names). 'Nexa  Software!' equals 'nexa software'; 'Nexa Soft' is only similar."""
    target = _slug(name)
    exact, similar = [], []
    for existing in db.scalars(select(Organization.name)):
        slug = _slug(existing)
        if slug == target:
            exact.append(existing)
        elif target and (target in slug or slug in target or difflib.SequenceMatcher(None, target, slug).ratio() >= 0.8):
            similar.append(existing)
    return exact, similar


# ----------------------------------------------------------------------------------------------
# the tools.  Signature:  fn(db, scope, user, **arguments) -> dict      (db = the normal WRITE session)
# ----------------------------------------------------------------------------------------------
def check_organization_name(db: Session, scope: Scope, user: User, name: str = "") -> dict:
    """Read-only duplicate check, run BEFORE asking the user for the other details."""
    name = (name or "").strip()
    if not name:
        raise ToolError("name is required.")
    exact, similar = _similar_names(db, name)
    rows = [{"organization": n, "match": "exact"} for n in exact] + [{"organization": n, "match": "similar"} for n in similar]
    return {"name": name, "exists": bool(exact), "similar_names": similar, "rows": rows, "count": len(rows),
            "message": ("An organization with this name already exists." if exact else
                        "Name is free." + (" Similar names exist; mention them to the user." if similar else ""))}


def create_organization(db: Session, scope: Scope, user: User, name: str = "", admin_name: str = "", admin_email: str = "") -> dict:
    name, admin_name, admin_email = (name or "").strip(), (admin_name or "").strip(), (admin_email or "").strip().lower()
    if not (name and admin_name and admin_email):
        raise ToolError("name, admin_name and admin_email are all required. Ask the user for the missing ones.")
    if len(name) > 150 or len(admin_name) > 150:
        raise ToolError("name and admin_name must be at most 150 characters.")
    try:
        admin_email = str(TypeAdapter(EmailStr).validate_python(admin_email)).lower()
    except ValidationError:
        raise ToolError(f"'{admin_email}' is not a valid email address.")

    exact, similar = _similar_names(db, name)
    if exact:
        raise ToolError(f"An organization named '{exact[0]}' already exists. Ask the user for a different name.")
    if db.scalar(select(User.id).where(func.lower(User.email) == admin_email)) or \
            db.scalar(select(Employee.id).where(func.lower(Employee.email) == admin_email)):
        raise ToolError(f"The email {admin_email} is already registered. Ask the user for another admin email.")

    summary = {"organization_name": name, "admin_name": admin_name, "admin_email": admin_email, "similar_existing_names": similar}
    if needs_confirmation(scope.user_id, f"create_org:{_slug(name)}:{admin_email}:{_slug(admin_name)}"):
        return {"status": "needs_confirmation", "summary": summary,
                "message": "NOT created yet. Show these details to the user and ask them to confirm"
                           + (f" (similar names already exist: {', '.join(similar)})" if similar else "")
                           + ". Only after the user says yes, call create_organization again with exactly the same arguments."}

    password = secrets.token_urlsafe(12)                    # 16 random characters; shown ONCE, the admin must change it at first sign-in
    organization, admin = create_organization_with_admin(db, user, name=name, admin_name=admin_name, admin_email=admin_email,
                                                         temporary_password=password)
    db.commit()
    return {"status": "created", "organization_id": organization.id, "organization": organization.name,
            "admin_username": admin.username, "admin_email": admin.email, "temporary_password": password,
            "count": 1, "rows": [{"organization": organization.name, "admin": admin.full_name, "admin_email": admin.email}],
            "message": "Created. Give the user the temporary password ONCE and tell them the admin must change it at first sign-in."}


def _upload_or_error(user: User, upload_id: str) -> Upload:
    upload = get_upload(upload_id, user.id)
    if upload is None:
        raise ToolError("Upload not found or expired. Ask the user to attach the file again.")
    return upload


def preview_upload(db: Session, scope: Scope, user: User, upload_id: str = "") -> dict:
    """Checks the file against the real data and reports what would happen. Writes NOTHING."""
    upload = _upload_or_error(user, upload_id)
    plan = imports.validate(db, upload.rows)
    upload.previewed = True
    table = plan.per_organization()
    return {"upload_id": upload.id, "filename": upload.filename, "total_rows": plan.total, "valid_rows": len(plan.valid),
            "invalid_rows": len(plan.errors), "attendance_records_to_add": len(plan.attendance_rows) - plan.already_exist,
            "attendance_records_already_in_database": plan.already_exist, "shifts_to_create": len(plan.new_shifts),
            "shift_assignments": plan.shift_assignments, "errors": plan.errors[:20],
            "rows": table, "count": len(table),
            "message": "Show the user this summary (and the first errors, if any). Ask whether to import it, and whether records that "
                       "already exist should be kept (default) or overwritten. Importing needs the user's confirmation."}


def import_upload(db: Session, scope: Scope, user: User, upload_id: str = "", overwrite: bool = False) -> dict:
    """Saves the previewed file. The first call only asks for confirmation; the repeated call in a later turn writes."""
    upload = _upload_or_error(user, upload_id)
    if not upload.previewed:
        raise ToolError("Call preview_upload first and show the summary to the user.")
    overwrite = bool(overwrite)
    plan = imports.validate(db, upload.rows)                # checked AGAIN: the data may have changed since the preview
    if not plan.valid:
        raise ToolError("There are no valid rows to import. Show the errors to the user.")
    if needs_confirmation(scope.user_id, f"import:{upload.id}:{overwrite}"):
        return {"status": "needs_confirmation", "valid_rows": len(plan.valid), "invalid_rows": len(plan.errors),
                "attendance_records_already_in_database": plan.already_exist, "overwrite_existing": overwrite,
                "message": f"NOT saved yet. Ask the user to confirm importing {len(plan.valid)} row(s)"
                           f"{' and OVERWRITING existing attendance' if overwrite else ''}. Only after they say yes, call import_upload "
                           f"again with exactly the same arguments."}
    result = imports.apply(db, plan, user, overwrite=overwrite)
    _uploads.pop(upload.id, None)                           # the file is used up
    return {"status": "imported", **result, "count": len(result["rows"])}


# ----------------------------------------------------------------------------------------------
# registry (what the model is told about) and the dispatcher used by the runner
# ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ActionDef:
    fn: Callable
    description: str
    params: dict
    required: tuple = ()


_S = {"type": "string"}
ACTIONS: dict[str, ActionDef] = {
    "check_organization_name": ActionDef(
        check_organization_name,
        "Check whether an organization with this name (or a very similar one) already exists. ALWAYS call this first when the user wants "
        "to create an organization, before asking for any other detail.",
        {"name": {**_S, "description": "the proposed organization name"}}, required=("name",)),
    "create_organization": ActionDef(
        create_organization,
        "Create a new organization and its first admin account. Needs the organization name, the admin's full name and the admin's email. "
        "The first call only asks for confirmation; repeat the identical call after the user confirms. The result contains a generated "
        "temporary password that you must give to the user once.",
        {"name": {**_S, "description": "organization name"}, "admin_name": {**_S, "description": "full name of the first admin (the CEO)"},
         "admin_email": {**_S, "description": "email of the first admin"}},
        required=("name", "admin_name", "admin_email")),
    "preview_upload": ActionDef(
        preview_upload,
        "Validate the Excel/CSV file the user attached (attendance and shifts) and show what would be saved. Writes nothing. "
        "Use the upload_id from the attached-file note in the user's message.",
        {"upload_id": {**_S, "description": "the upload_id of the attached file"}}, required=("upload_id",)),
    "import_upload": ActionDef(
        import_upload,
        "Save the previewed file's attendance records and shifts into the database. Only after preview_upload and the user's confirmation. "
        "The first call only asks for confirmation; repeat the identical call after the user says yes.",
        {"upload_id": {**_S, "description": "the upload_id of the attached file"},
         "overwrite": {"type": "boolean", "description": "true = replace attendance that already exists for the same employee and day; default false (keep existing)"}},
        required=("upload_id",)),
}
ACTION_NAMES = set(ACTIONS)


def action_specs(scope: Scope) -> list[dict]:
    """Tool list in Anthropic's format. Only the superadmin gets these; the organization admin gets an empty list."""
    if not scope.is_super:
        return []
    return [{"name": n, "description": a.description, "input_schema": {"type": "object", "properties": dict(a.params), "required": list(a.required)}}
            for n, a in ACTIONS.items()]


def run_action(db: Session, scope: Scope, user: User, name: str, arguments: Optional[dict]) -> dict:
    """Execute one action tool. Never raises: problems come back as {"error": ...} so the model can explain them to the user."""
    action = ACTIONS.get(name)
    if action is None or not scope.is_super:
        return {"error": f"Unknown tool '{name}'."}
    arguments = arguments if isinstance(arguments, dict) else {}
    clean = {k: v for k, v in arguments.items() if k in action.params}      # unknown arguments are dropped
    try:
        return action.fn(db, scope, user, **clean)
    except ToolError as e:
        return {"error": str(e)}
    except Exception:
        db.rollback()
        return {"error": "The action failed and nothing was saved. Please try again."}
