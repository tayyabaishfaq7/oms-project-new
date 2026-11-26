"""Day-by-day work summary of ONE employee: shift, presence and hours worked per day.

Used by the AI tool `employee_work_summary` and by GET /work-summary. Every day of the range gets a row:
  status = present / late / absent / leave (from attendance + approved leave), "off" (Saturday/Sunday without a record),
           "upcoming" (a future day)
  planned_hours = length of the employee's shift, worked_hours = check-out minus check-in
A day with no attendance row on a working day counts as absent (same rule as the "absent today" AI tool);
an employee without a shift has no working days, so nothing is counted as absent for them.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import TIMEZONE
from app.models import Attendance, Employee, LeaveRequest, Shift

LOCAL_TZ = ZoneInfo(TIMEZONE)
# Longest range allowed in one request.
MAX_DAYS = 62
# Statuses that count as 'worked that day'.
WORKED = ("present", "late")


def _hhmm(dt: Optional[datetime]) -> Optional[str]:
    """Naive UTC datetime from the database -> 'HH:MM' local time."""
    return None if dt is None else dt.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime("%H:%M")


def local_today() -> date:
    return datetime.now(LOCAL_TZ).date()


def shift_hours(shift: Optional[Shift]) -> float:
    """Planned length of a shift in hours (a shift that ends after midnight counts as 24h later)."""
    if not shift:
        return 0.0
    start = datetime.combine(date.min, shift.start_time)
    end = datetime.combine(date.min, shift.end_time)
    if end <= start:
        end += timedelta(days=1)
    return round((end - start).total_seconds() / 3600, 2)


# Build one row per calendar day of [start, end]. Raises ValueError for an invalid or too long range.
def summarize(db: Session, employee: Employee, start: date, end: date) -> dict:
    if end < start:
        raise ValueError("date_to must not be before date_from")
    if (end - start).days + 1 > MAX_DAYS:
        raise ValueError(f"Choose a range of at most {MAX_DAYS} days")
    today = local_today()
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    shift = db.get(Shift, employee.shift_id) if employee.shift_id else None
    planned = shift_hours(shift)

    # All attendance rows and approved leaves of the range, loaded once.
    records = {a.date: a for a in db.scalars(select(Attendance).where(
        Attendance.employee_id == employee.id, Attendance.date >= start, Attendance.date <= end))}
    leaves = db.scalars(select(LeaveRequest).where(
        LeaveRequest.employee_id == employee.id, LeaveRequest.status == "approved",
        LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)).all()

    # Decide each day's status in priority order: real attendance record > future day > weekend/no shift > approved leave > absent.
    rows, day = [], start
    while day <= end:
        rec = records.get(day)
        on_leave = any(l.start_date <= day <= l.end_date for l in leaves)
        if rec:
            status = rec.status
        elif day > today:
            status = "upcoming"
        elif day.weekday() >= 5 or not shift:                  # weekend, or no shift assigned: nothing is expected that day
            status = "off"
        elif on_leave:
            status = "leave"
        else:
            status = "absent"
        # Worked hours = check-out minus check-in (for today, if still at work, count until now).
        worked = 0.0
        if rec and rec.check_in:
            stop = rec.check_out or (now_utc if day == today else None)       # still at work today: count until now
            if stop:
                worked = max(0.0, round((stop - rec.check_in).total_seconds() / 3600, 2))
        rows.append({
            "date": day.isoformat(), "day": day.strftime("%a %d %b"), "shift": shift.name if shift else None,
            "planned_hours": planned if status in (*WORKED, "absent", "leave") else 0.0, "status": status,
            "check_in": _hhmm(rec.check_in) if rec else None, "check_out": _hhmm(rec.check_out) if rec else None,
            "worked_hours": worked})
        day += timedelta(days=1)

    # Totals over all rows.
    count = lambda st: sum(1 for r in rows if r["status"] == st)
    days_worked = sum(1 for r in rows if r["status"] in WORKED)
    total = round(sum(r["worked_hours"] for r in rows), 2)
    return {
        "employee_id": employee.id, "employee": employee.full_name, "from": start.isoformat(), "to": end.isoformat(),
        "shift": {"name": shift.name, "start": shift.start_time.strftime("%H:%M"), "end": shift.end_time.strftime("%H:%M"),
                  "hours": planned} if shift else None,
        "totals": {"days_present": count("present"), "days_late": count("late"), "days_absent": count("absent"),
                   "days_leave": count("leave"), "days_off": count("off"), "days_worked": days_worked,
                   "hours_worked": total, "hours_planned": round(sum(r["planned_hours"] for r in rows), 2),
                   "average_hours_per_worked_day": round(total / days_worked, 2) if days_worked else 0.0},
        "note": None if shift else "No shift is assigned to this employee, so days without attendance are not counted as absent.",
        "rows": rows,
    }
