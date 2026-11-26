"""GET /work-summary: day-by-day work of one employee (shift, presence, hours) plus chart-ready data.
Admins choose the employee (?employee_id=); an employee always gets their own summary. The superadmin has no access."""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app import work_summary as ws
from app.agents import charts
from app.core.database import DB
from app.dependencies import CurrentUser
from app.models import Employee

router = APIRouter(prefix="/work-summary", tags=["Work summary"])


# GET /work-summary - day-by-day work (shift, presence, hours) + chart data (?chart_type=bar|line|histogram|pie).
@router.get("")
def work_summary(user: CurrentUser, db: DB, employee_id: Optional[int] = None, date_from: Optional[date] = None,
                 date_to: Optional[date] = None, chart_type: Optional[str] = None):
    # Employees always get their own summary; admins must say which employee (?employee_id=); the superadmin has no access.
    if user.role == "employee":
        emp = db.scalar(select(Employee).where(Employee.user_id == user.id, Employee.is_deleted.is_(False)))
    elif user.role == "admin":
        if employee_id is None:
            raise HTTPException(400, "employee_id is required")
        emp = db.get(Employee, employee_id)
        if emp and (emp.organization_id != user.organization_id or emp.is_deleted):
            emp = None
    else:
        raise HTTPException(403, "Not available for this role")
    if not emp:
        raise HTTPException(404, "Employee not found")
    # Default range = the last 14 days.
    end = date_to or ws.local_today()
    start = date_from or end - timedelta(days=13)
    try:
        # app/work_summary.py does the day-by-day calculation; app/agents/charts.py turns it into chart data.
        summary = ws.summarize(db, emp, start, end)
        chart = charts.work_chart(summary, chart_type)
    except (ValueError, charts.ChartError) as exc:
        raise HTTPException(400, str(exc))
    return {**summary, "chart": chart}
