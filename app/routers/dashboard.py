"""Role-aware dashboard summaries; every tenant query is scoped to the signed-in user."""
from calendar import monthrange
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from sqlalchemy import case, func, select

from app.core.config import TIMEZONE
from app.core.database import DB
from app.dependencies import CurrentUser
from app.models import Attendance, Department, Employee, LeaveRequest, Organization

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])
LOCAL_TZ = ZoneInfo(TIMEZONE)


# 'Today' in the organization's local timezone.
def _today() -> date:
    return datetime.now(LOCAL_TZ).date()


# GET /dashboard/summary - returns different numbers depending on the caller's role (superadmin / admin / employee).
@router.get("/summary")
def dashboard_summary(db: DB, user: CurrentUser):
    """Return metrics appropriate to the user's role, without exposing other organizations."""
    today = _today()
    # SUPERADMIN: one summary row per organization plus global totals (no per-employee details).
    if user.role == "superadmin":
        rows = db.execute(
            select(
                Organization.id.label("organization_id"),
                Organization.name.label("organization"),
                func.count(case((Employee.is_deleted.is_(False), Employee.id), else_=None)).label("employees"),
                func.coalesce(func.sum(case((Employee.status == "active", 1), else_=0)), 0).label("active_employees"),
            )
            .select_from(Organization)
            .outerjoin(Employee, Employee.organization_id == Organization.id)
            .group_by(Organization.id, Organization.name)
            .order_by(Organization.name)
        ).mappings().all()
        organizations = [dict(row) for row in rows]
        return {
            "scope": "all",
            "organizations": organizations,
            "metrics": {
                "organizations": len(organizations),
                "employees": sum(row["employees"] for row in organizations),
                "active_employees": sum(row["active_employees"] for row in organizations),
            },
        }

    if user.organization_id is None:
        raise HTTPException(status_code=403, detail="This account is not linked to an organization")
    organization = db.get(Organization, user.organization_id)
    if organization is None:
        raise HTTPException(status_code=403, detail="This account is not linked to an organization")

    # ORGANIZATION ADMIN: headcount, today's attendance split by status, headcount per department, pending leaves.
    if user.role == "admin":
        active_count = db.scalar(
            select(func.count(Employee.id)).where(
                Employee.organization_id == user.organization_id,
                Employee.status == "active",
                Employee.is_deleted.is_(False),
            )
        ) or 0
        total_count = db.scalar(
            select(func.count(Employee.id)).where(Employee.organization_id == user.organization_id, Employee.is_deleted.is_(False))
        ) or 0
        status_rows = db.execute(
            select(Attendance.status, func.count(Attendance.id))
            .join(Employee, Employee.id == Attendance.employee_id)
            .where(
                Attendance.organization_id == user.organization_id,
                Attendance.date == today,
                Employee.status == "active",
            )
            .group_by(Attendance.status)
        ).all()
        status_counts = {status: count for status, count in status_rows}
        checked_in = sum(status_counts.values())
        # Fixed order of statuses so the chart always looks the same; 'not_checked_in' = active employees without a record today.
        attendance_by_status = [
            {"status": status, "count": status_counts.get(status, 0)}
            for status in ("present", "late", "absent", "leave")
        ]
        attendance_by_status.append({"status": "not_checked_in", "count": max(active_count - checked_in, 0)})

        # Keep empty departments visible on the chart as well as departments with employees.
        headcount_by_department = [
            {"department": name or "Unassigned", "count": count}
            for name, count in db.execute(
                select(Department.name, func.count(Employee.id))
                .select_from(Department)
                .outerjoin(
                    Employee,
                    (Employee.department_id == Department.id)
                    & (Employee.organization_id == user.organization_id)
                    & (Employee.is_deleted.is_(False)),
                )
                .where(Department.organization_id == user.organization_id)
                .group_by(Department.id, Department.name)
                .order_by(Department.name)
            ).all()
        ]
        unassigned_count = db.scalar(
            select(func.count(Employee.id)).where(
                Employee.organization_id == user.organization_id,
                Employee.department_id.is_(None),
                Employee.is_deleted.is_(False),
            )
        ) or 0
        if unassigned_count:
            headcount_by_department.append({"department": "Unassigned", "count": unassigned_count})

        pending_leaves = db.scalar(
            select(func.count(LeaveRequest.id)).where(
                LeaveRequest.organization_id == user.organization_id,
                LeaveRequest.status == "pending",
            )
        ) or 0
        return {
            "scope": "organization",
            "organization": organization.name,
            "metrics": {
                "employees": total_count,
                "active_employees": active_count,
                "present_today": status_counts.get("present", 0),
                "late_today": status_counts.get("late", 0),
                "absent_today": status_counts.get("absent", 0),
                "not_checked_in": max(active_count - checked_in, 0),
                "pending_leaves": pending_leaves,
            },
            "attendance_by_status": attendance_by_status,
            "headcount_by_department": headcount_by_department,
        }

    # EMPLOYEE: only their own numbers for the current month.
    employee = db.scalar(
        select(Employee).where(
            Employee.user_id == user.id,
            Employee.organization_id == user.organization_id,
        )
    )
    if employee is None:
        return {
            "scope": "employee",
            "organization": organization.name,
            "employee": None,
            "metrics": {"days_present": 0, "days_late": 0, "pending_leaves": 0},
        }

    month_start = date(today.year, today.month, 1)
    month_end = date(today.year, today.month, monthrange(today.year, today.month)[1])
    attendance = db.scalars(
        select(Attendance)
        .where(
            Attendance.organization_id == user.organization_id,
            Attendance.employee_id == employee.id,
            Attendance.date >= month_start,
            Attendance.date <= month_end,
        )
        .order_by(Attendance.date.desc())
    ).all()
    leaves = db.scalar(
        select(func.count(LeaveRequest.id)).where(
            LeaveRequest.organization_id == user.organization_id,
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status == "pending",
        )
    ) or 0
    return {
        "scope": "employee",
        "organization": organization.name,
        "employee": {
            "id": employee.id,
            "full_name": employee.full_name,
            "email": employee.email,
            "department_id": employee.department_id,
            "position_id": employee.position_id,
            "status": employee.status,
        },
        "metrics": {
            "days_present": sum(row.status in ("present", "late") for row in attendance),
            "days_late": sum(row.status == "late" for row in attendance),
            "pending_leaves": leaves,
        },
        "recent_attendance": [
            {"date": row.date.isoformat(), "status": row.status, "check_in": row.check_in, "check_out": row.check_out}
            for row in attendance[:10]
        ],
    }
