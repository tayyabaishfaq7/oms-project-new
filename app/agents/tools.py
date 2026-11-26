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

from app.core.config import AGENT_MAX_ROWS, TIMEZONE, TRACKING_CURRENT_MINUTES
from app import work_summary as ws
from app.agents import charts
from app.tracking import analytics as loc
from app.models import (Attendance, Location, LocationEvent, Department, Designation, Employee, LeaveRequest,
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


# Raised for bad arguments; the message is sent back to the model so it can correct itself.
class ToolError(Exception):
    """Bad arguments from the model: reported back to it as {"error": ...} so it can retry."""


# ----------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------
def today_local() -> date:
    return datetime.now(LOCAL_TZ).date()


# Convert Decimal / datetime / date values to JSON-friendly types.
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


# Base SELECT used by many tools. LEFT JOINs keep employees that have no department/designation/shift/manager.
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


# SQL EXISTS(...) condition: this employee has an approved leave covering the given day.
def _on_approved_leave(day: date):
    return exists().where(
        LeaveRequest.employee_id == Employee.id, LeaveRequest.status == "approved",
        LeaveRequest.start_date <= day, LeaveRequest.end_date >= day)


# ----------------------------------------------------------------------------------------------
# THE TOOLS   fn(db, scope, **arguments) -> {"rows": [...], "count": n, ...}
# ----------------------------------------------------------------------------------------------
# Tool (superadmin only): every organization with its employee count.
def list_organizations(db: Session, scope: Scope) -> dict:
    stmt = (select(Organization.id.label("organization_id"), Organization.name.label("organization"),
                   func.count(Employee.id).label("employees"))
            .select_from(Organization).outerjoin(Employee, Employee.organization_id == Organization.id)
            .group_by(Organization.id, Organization.name).order_by(Organization.id))
    return _rows(db, stmt)


# Tool: employees with joined names (department, position, shift, manager ...) and optional filters.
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


# Tool: full profile of ONE employee by id (an admin gets 'not found' for ids of other organizations).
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


# Tool: who checked in today (present or late) with local check-in time.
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


# Tool: who checked in late today.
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


# Tool: who is absent today = marked absent or no check-in yet (employees on approved leave are excluded).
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


# Tool: attendance rows for a date range (default last 7 days) + a per-status summary.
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


# Tool: leave requests with optional status/date filters.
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


# Tool: active employees per department; also returns a bar chart.
def headcount_by_department(db: Session, scope: Scope, organization=None) -> dict:
    dept_name = func.coalesce(Department.name, "Executives (no department)")
    stmt = (select(Organization.name.label("organization"), dept_name.label("department"),
                   func.count(Employee.id).label("active_employees"))
            .select_from(Employee)
            .join(Organization, Organization.id == Employee.organization_id)
            .outerjoin(Department, Department.id == Employee.department_id)
            .where(Employee.status == "active"))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    out = _rows(db, stmt.group_by(Organization.name, dept_name).order_by(Organization.name, dept_name))
    if out["rows"]:
        top = out["rows"][:15]
        labels = [f"{r['organization']}: {r['department']}" if scope.is_super else r["department"] for r in top]
        out["chart"] = charts.bar_chart("Active employees per department", labels, [r["active_employees"] for r in top], "Employees", "Employees")
    return out


# Tool: one summary row per organization (employees, departments, present/late today, pending leaves).
# Uses grouped queries (one per metric) instead of one query per organization.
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
# LOCATION TRACKING TOOLS (read-only; the heavy maths lives in app/tracking/analytics.py)
# ----------------------------------------------------------------------------------------------
def _org_id_for(db: Session, scope: Scope, organization: Any) -> Optional[int]:
    """Org agent: always its own organization. Superadmin: None (= all) or the organization asked for."""
    if not scope.is_super:
        return scope.organization_id
    if organization in (None, ""):
        return None
    if isinstance(organization, int) or str(organization).strip().isdigit():
        return int(organization)
    found = db.scalar(select(Organization.id).where(Organization.name.ilike(f"%{str(organization).strip()}%")))
    if found is None:
        raise ToolError(f"No organization matches '{organization}'")
    return found


def _find_employees(db: Session, scope: Scope, organization, employee_id, employee_name, limit: int = 20):
    """Resolve an employee by id or (partial) name inside the caller's scope. Returns a list of Employee rows."""
    stmt = (select(Employee.id, Employee.full_name, Organization.name.label("organization"), Employee.organization_id)
            .join(Organization, Organization.id == Employee.organization_id)
            .where(Employee.is_deleted.is_(False)))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    if employee_id not in (None, ""):
        try:
            stmt = stmt.where(Employee.id == int(employee_id))
        except (TypeError, ValueError):
            raise ToolError("employee_id must be a number")
    elif employee_name:
        stmt = stmt.where(Employee.full_name.ilike(f"%{str(employee_name).strip()}%"))
    else:
        return []
    return db.execute(stmt.order_by(Employee.full_name).limit(limit)).all()


def _day_range(date_from, date_to) -> tuple[datetime, datetime]:
    d1, d2 = _parse_date(date_from, "date_from"), _parse_date(date_to, "date_to")
    start, _ = loc.local_day_range(d1)
    _, end = loc.local_day_range(d2 or d1)
    if end <= start:
        raise ToolError("date_to must not be before date_from")
    return start, end


def employee_current_location(db: Session, scope: Scope, organization=None, employee_id=None, employee_name=None) -> dict:
    """Latest valid location of one employee (by id or name). With no employee: everyone seen in the last 24 hours."""
    now = loc.utc_now()
    people = _find_employees(db, scope, organization, employee_id, employee_name)
    if (employee_id not in (None, "") or employee_name) and not people:
        return {"rows": [], "count": 0, "truncated": False,
                "message": "No employee found" + (" in your organization" if not scope.is_super else "")}
    latest = select(LocationEvent.employee_id.label("eid"), func.max(LocationEvent.timestamp).label("ts")).where(
        LocationEvent.event_status == "valid")
    if people:
        latest = latest.where(LocationEvent.employee_id.in_([p.id for p in people]))
    else:
        latest = latest.where(LocationEvent.timestamp >= now - timedelta(hours=24))
    latest = latest.group_by(LocationEvent.employee_id).subquery()
    stmt = (select(Employee.id.label("employee_id"), Employee.full_name.label("employee"), Organization.name.label("organization"),
                   func.coalesce(Location.name, loc.UNKNOWN).label("location"), LocationEvent.timestamp.label("last_detected_utc"),
                   LocationEvent.source.label("source"))
            .select_from(Employee)
            .join(Organization, Organization.id == Employee.organization_id)
            .join(latest, latest.c.eid == Employee.id)
            .join(LocationEvent, and_(LocationEvent.employee_id == Employee.id, LocationEvent.timestamp == latest.c.ts))
            .outerjoin(Location, Location.id == LocationEvent.location_id))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    out = _rows(db, stmt.order_by(Organization.name, Employee.full_name))
    seen, rows = set(), []
    for r in out["rows"]:
        if r["employee_id"] in seen:
            continue
        seen.add(r["employee_id"])
        ts = datetime.fromisoformat(r.pop("last_detected_utc"))
        r["last_detected"] = loc.to_local(ts)
        r["minutes_ago"] = max(0, int((now - ts).total_seconds() // 60))
        r["state"] = "current" if r["minutes_ago"] <= TRACKING_CURRENT_MINUTES else "last_seen"
        rows.append(r)
    out["rows"], out["count"] = rows, len(rows)
    if people and not rows:
        out["message"] = "No location has been recorded for this employee yet"
    return out


def employee_location_history(db: Session, scope: Scope, organization=None, employee_id=None, employee_name=None,
                              date_from=None, date_to=None) -> dict:
    """Location events (newest first) in a date range; default today. Without an employee: events of everyone."""
    start, end = _day_range(date_from, date_to)
    people = _find_employees(db, scope, organization, employee_id, employee_name)
    if (employee_id not in (None, "") or employee_name) and not people:
        return {"rows": [], "count": 0, "truncated": False, "message": "No employee found"}
    stmt = (select(Employee.full_name.label("employee"), Organization.name.label("organization"),
                   func.coalesce(Location.name, loc.UNKNOWN).label("location"), LocationEvent.timestamp.label("time_utc"),
                   LocationEvent.source.label("source"))
            .select_from(LocationEvent)
            .join(Employee, Employee.id == LocationEvent.employee_id)
            .join(Organization, Organization.id == Employee.organization_id)
            .outerjoin(Location, Location.id == LocationEvent.location_id)
            .where(LocationEvent.event_status == "valid", LocationEvent.timestamp >= start, LocationEvent.timestamp < end))
    if people:
        stmt = stmt.where(LocationEvent.employee_id.in_([p.id for p in people]))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    out = _rows(db, stmt.order_by(LocationEvent.timestamp.desc()))
    for r in out["rows"]:
        r["time"] = loc.to_local(datetime.fromisoformat(r.pop("time_utc")))
    out["from"], out["to"] = loc.to_local(start), loc.to_local(end)
    return out


def employee_dwell_time(db: Session, scope: Scope, organization=None, employee_id=None, employee_name=None,
                        date_from=None, date_to=None, department=None, chart_type=None) -> dict:
    """Time spent per location. One employee -> breakdown + timeline + chart. No employee -> all employees (or one department)."""
    start, end = _day_range(date_from, date_to)
    if employee_id in (None, "") and not employee_name:
        org_id = _org_id_for(db, scope, organization)
        dept_id = None
        if department:
            dstmt = select(Department.id).where(Department.name.ilike(f"%{department}%"))
            if org_id is not None:
                dstmt = dstmt.where(Department.organization_id == org_id)
            dept_id = db.scalar(dstmt)
            if dept_id is None:
                return {"rows": [], "count": 0, "truncated": False, "message": f"No department matches '{department}'"}
        rows = loc.org_dwell_time(db, org_id, start, end, dept_id, limit=AGENT_MAX_ROWS)
        return {"rows": rows, "count": len(rows), "truncated": False, "from": loc.to_local(start), "to": loc.to_local(end),
                "chart": _chart(lambda: charts.dwell_chart({"locations": [{"location": r["location"], "hours": r["hours"]} for r in rows]},
                                                           "All employees", chart_type)) if rows else None}
    people = _find_employees(db, scope, organization, employee_id, employee_name)
    if not people:
        return {"rows": [], "count": 0, "truncated": False, "message": "No employee found"}
    if len(people) > 1:
        return {"rows": [{"employee_id": p.id, "employee": p.full_name, "organization": p.organization} for p in people],
                "count": len(people), "truncated": False, "message": "Several employees match; ask which one (use employee_id)"}
    p = people[0]
    res = loc.dwell_time(db, p.organization_id, p.id, start, end)
    rows = [{"employee": p.full_name, "organization": p.organization, **r} for r in res["locations"]]
    out = {"rows": rows, "count": len(rows), "truncated": False, "employee": p.full_name, "from": res["from"], "to": res["to"],
           "tracked_minutes": res["tracked_minutes"], "gap_minutes": res["gap_minutes"], "timeline": res["timeline"][:AGENT_MAX_ROWS],
           "chart": _chart(lambda: charts.dwell_chart(res, p.full_name, chart_type))}
    if not rows:
        out["message"] = "No tracked location events in this period"
    return out


def who_is_in_location(db: Session, scope: Scope, organization=None, location=None, department=None) -> dict:
    """Employees whose latest update (last hour) is at the location (partial name match). No location: everyone, with their place."""
    org_id = _org_id_for(db, scope, organization)
    rows = loc.occupancy(db, org_id, minutes=TRACKING_CURRENT_MINUTES, limit=2000)
    if location:
        rows = [r for r in rows if location.lower() in r["location"].lower()]
    if department:
        rows = [r for r in rows if r["department"] and department.lower() in r["department"].lower()]
    out = {"rows": rows[:AGENT_MAX_ROWS], "count": min(len(rows), AGENT_MAX_ROWS), "truncated": len(rows) > AGENT_MAX_ROWS,
           "window_minutes": TRACKING_CURRENT_MINUTES}
    if not rows:
        out["message"] = "Nobody has been detected there in the last hour"
    return out


def office_map(db: Session, scope: Scope, organization=None, employee_id=None, employee_name=None, location=None) -> dict:
    """Data for an office map: all locations (with geofence) and where people are. Optionally highlight one employee
    (by id or name) or everybody in one location. The browser draws the picture from the `map` field."""
    org_id = _org_id_for(db, scope, organization)
    ids = None
    if employee_id not in (None, "") or employee_name:
        people = _find_employees(db, scope, organization, employee_id, employee_name)
        if not people:
            return {"rows": [], "count": 0, "truncated": False, "message": "No employee found"}
        if org_id is None:
            org_id = people[0].organization_id
        ids = [p.id for p in people if p.organization_id == org_id]
    if org_id is None:
        raise ToolError("Tell me which organization the map is for")
    data = loc.map_data(db, org_id, ids)
    if location:
        for p in data["people"]:
            p["highlight"] = location.lower() in (p["location"] or "").lower()
        data["people"] = [p for p in data["people"] if p["highlight"]]
    rows = [{k: p[k] for k in ("employee", "department", "location", "last_detected", "minutes_ago", "state")} for p in data["people"]]
    out = {"rows": rows[:AGENT_MAX_ROWS], "count": min(len(rows), AGENT_MAX_ROWS), "truncated": len(rows) > AGENT_MAX_ROWS,
           "locations": [{"name": l["name"], "kind": l["kind"], "people_now": l["people"]} for l in data["locations"]], "map": data}
    if not rows:
        out["message"] = "Nobody was detected there recently; the map shows the locations only"
    return out


def _chart(build):
    """Run a chart builder; a bad chart_type becomes a ToolError the model can read and retry."""
    try:
        return build()
    except charts.ChartError as exc:
        raise ToolError(str(exc))


def employee_work_summary(db: Session, scope: Scope, organization=None, employee_id=None, employee_name=None,
                          date_from=None, date_to=None, chart_type=None) -> dict:
    """Day-by-day work of one employee (shift, present/absent, hours) + a chart. Without an employee: totals per employee."""
    d2 = _parse_date(date_to, "date_to") or ws.local_today()
    d1 = _parse_date(date_from, "date_from") or d2 - timedelta(days=13)          # default: the last 14 days
    if d1 > d2:
        raise ToolError("date_to must not be before date_from")
    if (d2 - d1).days + 1 > ws.MAX_DAYS:
        raise ToolError(f"Choose a range of at most {ws.MAX_DAYS} days")
    if employee_id in (None, "") and not employee_name:
        return _team_work_summary(db, scope, organization, d1, d2, chart_type)
    people = _find_employees(db, scope, organization, employee_id, employee_name)
    if not people:
        return {"rows": [], "count": 0, "truncated": False, "message": "No employee found"}
    if len(people) > 1:
        return {"rows": [{"employee_id": p.id, "employee": p.full_name, "organization": p.organization} for p in people],
                "count": len(people), "truncated": False, "message": "Several employees match; ask which one (use employee_id)"}
    emp = db.get(Employee, people[0].id)
    summary = ws.summarize(db, emp, d1, d2)
    rows = [{"employee": emp.full_name, "organization": people[0].organization, **r} for r in summary["rows"]]
    return {"rows": rows[:AGENT_MAX_ROWS], "count": min(len(rows), AGENT_MAX_ROWS), "truncated": len(rows) > AGENT_MAX_ROWS,
            "employee": emp.full_name, "from": summary["from"], "to": summary["to"], "shift": summary["shift"], "note": summary["note"],
            "totals": summary["totals"], "chart": _chart(lambda: charts.work_chart(summary, chart_type))}


def _team_work_summary(db: Session, scope: Scope, organization, d1: date, d2: date, chart_type) -> dict:
    """Everyone's attendance days and hours worked in the range (one row per employee)."""
    stmt = (select(Employee.id, Employee.full_name, Organization.name.label("organization"), Department.name.label("department"),
                   Attendance.status, Attendance.check_in, Attendance.check_out)
            .select_from(Attendance)
            .join(Employee, Employee.id == Attendance.employee_id)
            .join(Organization, Organization.id == Employee.organization_id)
            .outerjoin(Department, Department.id == Employee.department_id)
            .where(Attendance.date >= d1, Attendance.date <= d2, Employee.is_deleted.is_(False)))
    stmt = _scope(stmt, scope, Employee.organization_id, organization)
    agg: dict[int, dict] = {}
    for r in db.execute(stmt).all():
        a = agg.setdefault(r.id, {"employee": r.full_name, "organization": r.organization, "department": r.department,
                                  "days_present": 0, "days_late": 0, "days_on_leave": 0, "hours_worked": 0.0})
        if r.status == "present":
            a["days_present"] += 1
        elif r.status == "late":
            a["days_late"] += 1
        elif r.status == "leave":
            a["days_on_leave"] += 1
        if r.check_in and r.check_out:
            a["hours_worked"] += max(0.0, (r.check_out - r.check_in).total_seconds() / 3600)
    rows = sorted(({**a, "hours_worked": round(a["hours_worked"], 1)} for a in agg.values()), key=lambda a: -a["hours_worked"])
    out = {"rows": rows[:AGENT_MAX_ROWS], "count": min(len(rows), AGENT_MAX_ROWS), "truncated": len(rows) > AGENT_MAX_ROWS,
           "from": d1.isoformat(), "to": d2.isoformat()}
    if not rows:
        out["message"] = "No attendance records in this period"
        return out
    kind = charts.check_type(chart_type, ("bar", "histogram", "pie")) if chart_type else "bar"
    top = rows[:15]
    if kind == "histogram":
        labels, counts = charts._histogram([r["hours_worked"] for r in rows], width=10)
        out["chart"] = {"type": "histogram", "title": f"Employees by total hours worked ({d1} to {d2})", "x": labels,
                        "series": [{"name": "Employees", "values": counts}], "x_label": "Total hours worked", "y_label": "Employees"}
    elif kind == "pie":
        parts = [("Present", sum(r["days_present"] for r in rows)), ("Late", sum(r["days_late"] for r in rows)),
                 ("On leave", sum(r["days_on_leave"] for r in rows))]
        parts = [p for p in parts if p[1] > 0]
        out["chart"] = {"type": "pie", "title": f"Attendance days ({d1} to {d2})", "x": [p[0] for p in parts],
                        "series": [{"name": "Days", "values": [p[1] for p in parts]}]}
    else:
        out["chart"] = charts.bar_chart(f"Hours worked per employee, top {len(top)} ({d1} to {d2})", [r["employee"] for r in top],
                                        [r["hours_worked"] for r in top], "Hours worked", "Hours")
    return out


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

# The registry: tool name -> function + description shown to the model + parameters it may pass.
# No tool has an 'organization_id' parameter for org admins; scope comes from the logged-in user.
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
    "employee_work_summary": ToolDef(
        employee_work_summary,
        "DAY-BY-DAY WORK of an employee: for every day of a date range (default last 14 days) the shift, present/late/absent/leave, "
        "check-in/out and hours worked, plus totals and a chart. Use it for 'how many days did Ali work', 'show Ali's work hours', "
        "'was Ali present this week'. Without an employee: hours and attendance days of every employee. "
        "If the user asks for a specific graph style pass chart_type (bar, line, histogram or pie); otherwise leave it out.",
        {"employee_id": _I, "employee_name": _S, "date_from": _DATE, "date_to": _DATE, "chart_type": {**_S, "description": "chart style: bar (default), line, histogram or pie. Leave empty to let the tool choose the default."}}),
    "employee_current_location": ToolDef(
        employee_current_location,
        "WHERE an employee is right now: latest detected location with time and whether it is current or only last seen. "
        "Give employee_id or employee_name. With neither: everyone detected in the last 24 hours.",
        {"employee_id": _I, "employee_name": {**_S, "description": "full or partial employee name"}}),
    "employee_location_history": ToolDef(
        employee_location_history,
        "Location events (where and when an employee was detected), newest first, for a date range (default today).",
        {"employee_id": _I, "employee_name": _S, "date_from": _DATE, "date_to": _DATE}),
    "employee_dwell_time": ToolDef(
        employee_dwell_time,
        "HOW LONG employees spent at each location (hours, visits, timeline) for a date range (default today). "
        "With employee_id/employee_name: that employee (also returns a chart). Without: all employees, optionally one department.",
        {"employee_id": _I, "employee_name": _S, "department": {**_S, "description": "department name (only when no employee given)"},
         "date_from": _DATE, "date_to": _DATE, "chart_type": {**_S, "description": "bar (default) or pie"}}),
    "office_map": ToolDef(
        office_map,
        "DRAW A MAP of the office/campus with every location and the people in it. Use it for 'show me the office map', "
        "'show where Ali is on the map' (employee_name) or 'show who is in the cafeteria on the map' (location). "
        "The browser draws the map; you only describe it in one or two sentences.",
        {"employee_id": _I, "employee_name": _S, "location": {**_S, "description": "highlight people in this location (partial name)"}}),
    "who_is_in_location": ToolDef(
        who_is_in_location,
        "Which employees are in a location right now (latest update within the last hour), e.g. 'who is in the main office?'.",
        {"location": {**_S, "description": "location name, partial match"}, "department": _S}),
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
