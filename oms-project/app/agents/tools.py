"""
THE AGENTS' TOOLS  (the only way an AI agent can touch the database)

SECURITY DESIGN
* The LLM never writes SQL. It can only call the fixed, read-only functions below.
* ORGANIZATION SCOPE IS ENFORCED HERE, IN CODE, NOT IN THE PROMPT:
    - org agent  : every query is filtered with  organization_id == scope.organization_id  (taken from the
                   logged-in user, never from the chat). The tool schemas the model sees have NO
                   organization parameter, and if the model sends one anyway it is dropped.
    - super agent: tools accept an optional `organization` (id or name) filter; only a superadmin can ever
                   reach this scope.
* Every query is SELECT only, with JOINs to organizations, departments, positions, designations and shifts,
  so answers contain readable names, not just ids. Hard cap of AGENT_MAX_ROWS rows per call.
* Passwords / password hashes are never selected.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.config import AGENT_MAX_ROWS, TIMEZONE
from app.models import (Attendance, Department, Designation, Employee, LeaveRequest,
                        Organization, Position, Shift, User)

LOCAL_TZ = ZoneInfo(TIMEZONE)


@dataclass(frozen=True)
class Scope:
    """Who is asking. organization_id is None ONLY for the superadmin (= all organizations)."""
    user_id: int
    role: str                                  # 'superadmin' or 'admin'
    organization_id: Optional[int] = None

    @property
    def is_super(self) -> bool:
        return self.role == "superadmin"

    @property
    def kind(self) -> str:
        return "super" if self.is_super else "org"


class ToolError(Exception):
    """Bad arguments from the model: reported back to it as {"error": ...} so it can retry."""


# ----------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------
def today_local() -> date:
    return datetime.now(LOCAL_TZ).date()


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.isoformat(timespec="minutes")
    if isinstance(v, (date, time)):
        return v.isoformat()
    return v


def _rows(db: Session, stmt, limit: int = AGENT_MAX_ROWS) -> dict:
    """Run a SELECT with a hard row cap. Returns {"rows": [...], "count": n, "truncated": bool}."""
    res = db.execute(stmt.limit(limit + 1)).mappings().all()
    truncated = len(res) > limit
    rows = [{k: _jsonable(v) for k, v in r.items()} for r in res[:limit]]
    return {"rows": rows, "count": len(rows), "truncated": truncated}


def _scope(stmt, scope: Scope, org_col, organization: Any = None):
    """THE multi-tenancy filter. Organization is always joined in the statement (Organization.name)."""
    if not scope.is_super:
        return stmt.where(org_col == scope.organization_id)            # forced from the logged-in user
    if organization in (None, ""):
        return stmt
    if isinstance(organization, int) or str(organization).strip().isdigit():
        return stmt.where(org_col == int(organization))
    return stmt.where(Organization.name.ilike(f"%{str(organization).strip()}%"))


def _parse_date(value: Any, name: str) -> Optional[date]:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ToolError(f"{name} must look like YYYY-MM-DD")


def _local_hhmm(dt: Optional[datetime]) -> Optional[str]:
    """Attendance times are stored as naive UTC -> show them in the organization's local time."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime("%H:%M")


def _employee_select(*extra):
    """Employee + every JOIN a human wants to read (organization, department, position, designation, shift, manager)."""
    mgr = aliased(Employee)
    stmt = (
        select(
            Employee.id.label("employee_id"),
            Organization.name.label("organization"),
            Employee.full_name,
            Employee.email,
            Employee.phone,
            Department.name.label("department"),
            Position.title.label("position"),
            Designation.title.label("designation"),
            Shift.name.label("shift"),
            mgr.full_name.label("manager"),
            Employee.hire_date,
            Employee.status,
            *extra,
        )
        .select_from(Employee)
        .join(Organization, Organization.id == Employee.organization_id)
        .join(Position, Position.id == Employee.position_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(Designation, Designation.id == Employee.designation_id)
        .outerjoin(Shift, Shift.id == Employee.shift_id)
        .outerjoin(mgr, mgr.id == Employee.manager_id)
    )
    return stmt


def _on_approved_leave(day: date):
    return exists().where(
        LeaveRequest.employee_id == Employee.id, LeaveRequest.status == "approved",
        LeaveRequest.start_date <= day, LeaveRequest.end_date >= day)


# ----------------------------------------------------------------------------------------------
# THE TOOLS   fn(db, scope, **arguments) -> {"rows": [...], "count": n, ...}
# ----------------------------------------------------------------------------------------------
def list_organizations(db: Session, scope: Scope) -> dict:
    stmt = (select(Organization.id.label("organization_id"), Organization.name.label("organization"),
                   func.count(Employee.id).label("employees"))
            .select_from(Organization).outerjoin(Employee, Employee.organization_id == Organization.id)
            .group_by(Organization.id, Organization.name).order_by(Organization.id))
    return _rows(db, stmt)


def list_employees(db: Session, scope: Scope, organization=None, department=None, status=None, search=None,
                   position=None) -> dict:
    stmt = _employee_select(Employee.salary)
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    if department:
        stmt = stmt.where(Department.name.ilike(f"%{department}%"))
    if position:
        stmt = stmt.where(or_(Position.title.ilike(f"%{position}%"), Designation.title.ilike(f"%{position}%")))
    if status:
        stmt = stmt.where(Employee.status == str(status).lower())
    if search:
        stmt = stmt.where(or_(Employee.full_name.ilike(f"%{search}%"), Employee.email.ilike(f"%{search}%")))
    return _rows(db, stmt.order_by(Organization.name, Employee.id))


def get_employee(db: Session, scope: Scope, employee_id=None, organization=None) -> dict:
    if employee_id is None:
        raise ToolError("employee_id is required")
    try:
        employee_id = int(employee_id)
    except (TypeError, ValueError):
        raise ToolError("employee_id must be a number")
    stmt = (_employee_select(Employee.salary, Employee.national_id, Employee.manager_id,
                             Position.rank.label("position_rank"), User.username.label("login_username"),
                             User.role.label("login_role"))
            .join(User, User.id == Employee.user_id)
            .where(Employee.id == employee_id))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    out = _rows(db, stmt)
    if not out["rows"]:                                   # also what an admin gets for another organization's id
        out["message"] = f"No employee with id {employee_id} was found" + ("" if scope.is_super else " in your organization")
    return out


def employees_present_today(db: Session, scope: Scope, organization=None, department=None) -> dict:
    day = today_local()
    stmt = (_employee_select(Attendance.status.label("attendance_status"), Attendance.check_in)
            .join(Attendance, and_(Attendance.employee_id == Employee.id, Attendance.date == day))
            .where(Attendance.status.in_(["present", "late"])))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    if department:
        stmt = stmt.where(Department.name.ilike(f"%{department}%"))
    out = _rows(db, stmt.order_by(Organization.name, Employee.id))
    for r in out["rows"]:
        r["check_in"] = _local_hhmm(datetime.fromisoformat(r["check_in"])) if r.get("check_in") else None
    out["date"] = day.isoformat()
    return out


def employees_late_today(db: Session, scope: Scope, organization=None, department=None) -> dict:
    day = today_local()
    stmt = (_employee_select(Attendance.check_in)
            .join(Attendance, and_(Attendance.employee_id == Employee.id, Attendance.date == day))
            .where(Attendance.status == "late"))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    if department:
        stmt = stmt.where(Department.name.ilike(f"%{department}%"))
    out = _rows(db, stmt.order_by(Organization.name, Employee.id))
    for r in out["rows"]:
        r["check_in"] = _local_hhmm(datetime.fromisoformat(r["check_in"])) if r.get("check_in") else None
    out["date"] = day.isoformat()
    return out


def employees_absent_today(db: Session, scope: Scope, organization=None, department=None) -> dict:
    """Active employees WITH a shift who are marked absent today or have not checked in yet (approved leave excluded)."""
    day = today_local()
    stmt = (_employee_select(Attendance.status.label("attendance_status"))
            .outerjoin(Attendance, and_(Attendance.employee_id == Employee.id, Attendance.date == day))
            .where(Employee.status == "active", Employee.shift_id.is_not(None),
                   or_(Attendance.id.is_(None), Attendance.status == "absent"),
                   ~_on_approved_leave(day)))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    if department:
        stmt = stmt.where(Department.name.ilike(f"%{department}%"))
    out = _rows(db, stmt.order_by(Organization.name, Employee.id))
    for r in out["rows"]:
        r["reason"] = "marked absent" if r.pop("attendance_status") == "absent" else "no check-in recorded yet"
    out["date"] = day.isoformat()
    return out


def attendance_report(db: Session, scope: Scope, organization=None, employee_id=None, date_from=None, date_to=None) -> dict:
    d_to = _parse_date(date_to, "date_to") or today_local()
    d_from = _parse_date(date_from, "date_from") or (d_to - timedelta(days=6))
    stmt = (select(Organization.name.label("organization"), Employee.id.label("employee_id"), Employee.full_name,
                   Department.name.label("department"), Shift.name.label("shift"), Attendance.date,
                   Attendance.status, Attendance.check_in, Attendance.check_out)
            .select_from(Attendance)
            .join(Employee, Employee.id == Attendance.employee_id)
            .join(Organization, Organization.id == Attendance.organization_id)
            .outerjoin(Department, Department.id == Employee.department_id)
            .outerjoin(Shift, Shift.id == Employee.shift_id)
            .where(Attendance.date >= d_from, Attendance.date <= d_to))
    stmt = _scope(stmt, scope, Attendance.organization_id, organization)
    if employee_id not in (None, ""):
        try:
            stmt = stmt.where(Employee.id == int(employee_id))
        except (TypeError, ValueError):
            raise ToolError("employee_id must be a number")
    out = _rows(db, stmt.order_by(Attendance.date.desc(), Organization.name, Employee.id))
    for r in out["rows"]:
        r["check_in"] = _local_hhmm(datetime.fromisoformat(r["check_in"])) if r.get("check_in") else None
        r["check_out"] = _local_hhmm(datetime.fromisoformat(r["check_out"])) if r.get("check_out") else None
    summary = (select(Organization.name.label("organization"), Attendance.status, func.count(Attendance.id).label("days"))
               .select_from(Attendance).join(Employee, Employee.id == Attendance.employee_id)
               .join(Organization, Organization.id == Attendance.organization_id)
               .where(Attendance.date >= d_from, Attendance.date <= d_to))
    summary = _scope(summary, scope, Attendance.organization_id, organization)
    if employee_id not in (None, ""):
        summary = summary.where(Employee.id == int(employee_id))
    out["summary"] = _rows(db, summary.group_by(Organization.name, Attendance.status).order_by(Organization.name))["rows"]
    out["date_from"], out["date_to"] = d_from.isoformat(), d_to.isoformat()
    return out


def leave_requests(db: Session, scope: Scope, organization=None, status=None, date_from=None, date_to=None) -> dict:
    d_from, d_to = _parse_date(date_from, "date_from"), _parse_date(date_to, "date_to")
    stmt = (select(LeaveRequest.id.label("leave_id"), Organization.name.label("organization"),
                   Employee.id.label("employee_id"), Employee.full_name, Department.name.label("department"),
                   Position.title.label("position"), LeaveRequest.leave_type, LeaveRequest.start_date,
                   LeaveRequest.end_date, LeaveRequest.status, LeaveRequest.reason)
            .select_from(LeaveRequest)
            .join(Employee, Employee.id == LeaveRequest.employee_id)
            .join(Organization, Organization.id == LeaveRequest.organization_id)
            .join(Position, Position.id == Employee.position_id)
            .outerjoin(Department, Department.id == Employee.department_id))
    stmt = _scope(stmt, scope, LeaveRequest.organization_id, organization)
    if status:
        stmt = stmt.where(LeaveRequest.status == str(status).lower())
    if d_from:
        stmt = stmt.where(LeaveRequest.end_date >= d_from)
    if d_to:
        stmt = stmt.where(LeaveRequest.start_date <= d_to)
    return _rows(db, stmt.order_by(Organization.name, LeaveRequest.start_date.desc()))


def headcount_by_department(db: Session, scope: Scope, organization=None) -> dict:
    dept_name = func.coalesce(Department.name, "Executives (no department)")
    stmt = (select(Organization.name.label("organization"), dept_name.label("department"),
                   func.count(Employee.id).label("active_employees"))
            .select_from(Employee)
            .join(Organization, Organization.id == Employee.organization_id)
            .outerjoin(Department, Department.id == Employee.department_id)
            .where(Employee.status == "active"))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    return _rows(db, stmt.group_by(Organization.name, dept_name).order_by(Organization.name, dept_name))


def org_summary(db: Session, scope: Scope, organization=None) -> dict:
    day = today_local()
    orgs = select(Organization.id, Organization.name).select_from(Organization)
    if not scope.is_super:
        orgs = orgs.where(Organization.id == scope.organization_id)
    elif organization not in (None, ""):
        orgs = _scope(orgs, scope, Organization.id, organization)
    org_rows = db.execute(orgs.order_by(Organization.id)).all()
    ids = [o.id for o in org_rows]
    if not ids:
        return {"rows": [], "count": 0, "truncated": False}

    def grouped(stmt):
        return {oid: n for oid, n in db.execute(stmt).all()}

    total = grouped(select(Employee.organization_id, func.count(Employee.id)).where(Employee.organization_id.in_(ids)).group_by(Employee.organization_id))
    active = grouped(select(Employee.organization_id, func.count(Employee.id)).where(Employee.organization_id.in_(ids), Employee.status == "active").group_by(Employee.organization_id))
    depts = grouped(select(Department.organization_id, func.count(Department.id)).where(Department.organization_id.in_(ids)).group_by(Department.organization_id))
    present = grouped(select(Attendance.organization_id, func.count(Attendance.id)).where(Attendance.organization_id.in_(ids), Attendance.date == day, Attendance.status.in_(["present", "late"])).group_by(Attendance.organization_id))
    late = grouped(select(Attendance.organization_id, func.count(Attendance.id)).where(Attendance.organization_id.in_(ids), Attendance.date == day, Attendance.status == "late").group_by(Attendance.organization_id))
    pending = grouped(select(LeaveRequest.organization_id, func.count(LeaveRequest.id)).where(LeaveRequest.organization_id.in_(ids), LeaveRequest.status == "pending").group_by(LeaveRequest.organization_id))
    rows = [{"organization_id": o.id, "organization": o.name, "total_employees": total.get(o.id, 0),
             "active_employees": active.get(o.id, 0), "departments": depts.get(o.id, 0),
             "present_today": present.get(o.id, 0), "late_today": late.get(o.id, 0),
             "pending_leave_requests": pending.get(o.id, 0)} for o in org_rows]
    return {"rows": rows, "count": len(rows), "truncated": False, "date": day.isoformat()}


# ----------------------------------------------------------------------------------------------
# TOOL REGISTRY  (what the model is told about)
# ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ToolDef:
    fn: Callable
    description: str
    params: dict                      # name -> JSON-schema fragment (WITHOUT 'organization')
    required: tuple = ()
    super_only: bool = False          # not offered to the org agent at all
    takes_org: bool = True            # super agent gets an optional 'organization' filter on this tool


_S, _I = {"type": "string"}, {"type": "integer"}
_DATE = {"type": "string", "description": "date as YYYY-MM-DD"}

TOOLS: dict[str, ToolDef] = {
    "list_organizations": ToolDef(list_organizations, "List all organizations with their employee counts.", {}, super_only=True, takes_org=False),
    "list_employees": ToolDef(
        list_employees,
        "List employees with organization, department, position, designation, shift, manager, hire date, status and salary. "
        "Use filters to narrow down. status is 'active' or 'resigned'.",
        {"department": {**_S, "description": "department name (partial match)"},
         "position": {**_S, "description": "position or designation title (partial match)"},
         "status": {**_S, "description": "active or resigned"},
         "search": {**_S, "description": "part of the employee name or email"}}),
    "get_employee": ToolDef(
        get_employee,
        "Full profile of ONE employee by employee id (all joined names, manager, salary, national id, login username).",
        {"employee_id": {**_I, "description": "the employee id"}}, required=("employee_id",)),
    "employees_present_today": ToolDef(
        employees_present_today, "Employees who checked in today (present or late), with check-in time.",
        {"department": {**_S, "description": "department name (partial match)"}}),
    "employees_late_today": ToolDef(
        employees_late_today, "Employees who checked in LATE today.",
        {"department": {**_S, "description": "department name (partial match)"}}),
    "employees_absent_today": ToolDef(
        employees_absent_today,
        "Active employees with a shift who are marked absent today or have not checked in yet (approved leave excluded).",
        {"department": {**_S, "description": "department name (partial match)"}}),
    "attendance_report": ToolDef(
        attendance_report,
        "Daily attendance rows (status, check-in, check-out) plus a status summary for a date range. Default: last 7 days.",
        {"employee_id": {**_I, "description": "only this employee id"}, "date_from": _DATE, "date_to": _DATE}),
    "leave_requests": ToolDef(
        leave_requests, "Leave requests with employee, department, type, dates, status (pending/approved/rejected) and reason.",
        {"status": {**_S, "description": "pending, approved or rejected"}, "date_from": _DATE, "date_to": _DATE}),
    "headcount_by_department": ToolDef(
        headcount_by_department, "Number of active employees per department (per organization).", {}),
    "org_summary": ToolDef(
        org_summary,
        "One summary row per organization: total/active employees, departments, present and late today, pending leave requests.", {}),
}


def tool_specs(scope: Scope) -> list[dict]:
    """The tool list in Anthropic's format. The org agent's tools contain NO organization parameter."""
    specs = []
    for name, t in TOOLS.items():
        if t.super_only and not scope.is_super:
            continue
        props = dict(t.params)
        if scope.is_super and t.takes_org:
            props["organization"] = {"type": "string", "description": "optional: organization id or name; leave empty for ALL organizations"}
        specs.append({"name": name, "description": t.description,
                      "input_schema": {"type": "object", "properties": props, "required": list(t.required)}})
    return specs


def run_tool(db: Session, scope: Scope, name: str, arguments: Optional[dict]) -> dict:
    """Execute one tool call from the model. Never raises: errors come back as {"error": ...}."""
    tool = TOOLS.get(name)
    if tool is None or (tool.super_only and not scope.is_super):
        return {"error": f"Unknown tool '{name}'."}
    arguments = arguments if isinstance(arguments, dict) else {}
    allowed = set(tool.params) | ({"organization"} if scope.is_super and tool.takes_org else set())
    clean = {k: v for k, v in arguments.items() if k in allowed}        # drops organization_id / organization for the org agent
    ignored = sorted(set(arguments) - allowed)
    try:
        out = tool.fn(db, scope, **clean)
    except ToolError as e:
        return {"error": str(e)}
    except Exception:                                                    # DB problem: do not leak internals to the model
        db.rollback()
        return {"error": "The query failed. Try again with different arguments."}
    if ignored:
        out["ignored_arguments"] = ignored
    return out
