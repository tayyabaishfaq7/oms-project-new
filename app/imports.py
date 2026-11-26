"""
EXCEL / CSV IMPORT of attendance and shifts  (the "system was down, load the sheet afterwards" feature)

HOW IT IS USED
  1. The superadmin uploads a .xlsx or .csv file in the AI assistant page   (POST /agent/super/upload).
  2. The rows are parsed and kept in the server's MEMORY (app/agents/actions.py), nothing is written yet.
  3. The superadmin asks the assistant to check the file  -> validate() runs and a PREVIEW is shown.
  4. After the superadmin confirms, apply() writes attendance rows / shifts into the database.

FILE FORMAT  (one row per employee per day; column names are not case sensitive)
  required : organization, employee_email
  optional : shift, shift_start, shift_end      -> assigns the employee to a shift (creates it if start+end are given)
             date, check_in, check_out, status  -> one attendance record (status = present / late / absent / leave;
                                                   if empty it is worked out from check_in and the employee's shift)
  Times are LOCAL time (TIMEZONE in .env) and are stored as UTC like every other attendance row.
"""
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.core.config import LATE_GRACE_MINUTES, TIMEZONE
from app.models import Attendance, Employee, Organization, Shift, User

LOCAL_TZ = ZoneInfo(TIMEZONE)
MAX_ROWS = 5000                        # one upload may hold at most this many rows (keeps server memory small)
MAX_BYTES = 5 * 1024 * 1024            # 5 MB per file
REQUIRED_COLUMNS = ("organization", "employee_email")
KNOWN_COLUMNS = ("organization", "employee_email", "shift", "shift_start", "shift_end", "date", "check_in", "check_out", "status")
STATUSES = {"present", "late", "absent", "leave"}

# Other spellings that people use in their sheets -> our column name.
ALIASES = {
    "org": "organization", "organisation": "organization", "organization_name": "organization", "company": "organization",
    "email": "employee_email", "employee": "employee_email", "e-mail": "employee_email", "employee_e-mail": "employee_email",
    "shift_name": "shift", "start_time": "shift_start", "end_time": "shift_end", "shift_starts": "shift_start", "shift_ends": "shift_end",
    "attendance_date": "date", "day": "date",
    "checkin": "check_in", "check-in": "check_in", "time_in": "check_in", "in": "check_in",
    "checkout": "check_out", "check-out": "check_out", "time_out": "check_out", "out": "check_out",
}


class ImportFileError(ValueError):
    """The file itself is unusable (wrong type, too big, missing columns, empty). The message is shown to the user."""


# ----------------------------------------------------------------------------------------------
# 1. read the file -> list of plain dict rows
# ----------------------------------------------------------------------------------------------
def read_table(content: bytes, filename: str) -> list[dict[str, str]]:
    """Parse an uploaded .xlsx / .csv into rows of text. Raises ImportFileError for anything unusable."""
    if len(content) > MAX_BYTES:
        raise ImportFileError("The file is larger than 5 MB.")
    name = (filename or "").lower()
    try:
        if name.endswith(".csv"):
            # dtype=str keeps values exactly as written (no 'helpful' number/date conversion).
            df = pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False, encoding="utf-8-sig")
        elif name.endswith(".xlsx"):
            df = pd.read_excel(io.BytesIO(content), dtype=str, keep_default_na=False, engine="openpyxl")
        else:
            raise ImportFileError("Only .xlsx and .csv files are supported.")
    except ImportFileError:
        raise
    except Exception:
        raise ImportFileError("The file could not be read. Make sure it is a valid Excel (.xlsx) or CSV file.")

    # Normalise column names: 'Check In' -> 'check_in', then map aliases ('email' -> 'employee_email').
    renamed = {}
    for col in df.columns:
        key = re.sub(r"\s+", "_", str(col).strip().lower())
        renamed[col] = ALIASES.get(key, key)
    df = df.rename(columns=renamed)
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ImportFileError(f"Missing required column(s): {', '.join(missing)}. Required: organization, employee_email.")

    rows = []
    for index, record in enumerate(df.to_dict("records")):
        row = {c: str(record.get(c, "") or "").strip() for c in KNOWN_COLUMNS}
        if not any(row.values()):
            continue                                              # skip completely empty lines
        row["_row"] = index + 2                                   # spreadsheet row number (row 1 is the header)
        rows.append(row)
    if not rows:
        raise ImportFileError("The file has no data rows.")
    if len(rows) > MAX_ROWS:
        raise ImportFileError(f"The file has {len(rows)} rows; the limit is {MAX_ROWS} per upload. Split it into smaller files.")
    return rows


# ----------------------------------------------------------------------------------------------
# 2. small parsers
# ----------------------------------------------------------------------------------------------
def _parse_date(text: str) -> date:
    text = re.split(r"[ T]", text.strip(), maxsplit=1)[0]
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):          # day-first formats are normal in Pakistan
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"'{text}' is not a valid date (use YYYY-MM-DD or DD/MM/YYYY)")


def _parse_time(text: str) -> time:
    text = text.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}[ T]", text):                        # Excel gives '2026-11-17 09:05:00'
        text = re.split(r"[ T]", text, maxsplit=1)[1]
    text = text.split(".")[0].upper()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M %p", "%I:%M:%S %p", "%I:%M%p"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise ValueError(f"'{text}' is not a valid time (use HH:MM, for example 09:05)")


def _local_to_utc_naive(day: date, clock: time) -> datetime:
    """Local wall-clock time -> naive UTC (the format of every DateTime column in this project)."""
    return datetime.combine(day, clock, tzinfo=LOCAL_TZ).astimezone(timezone.utc).replace(tzinfo=None)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


# ----------------------------------------------------------------------------------------------
# 3. validate against the database (used for the preview AND again right before saving)
# ----------------------------------------------------------------------------------------------
@dataclass
class Plan:
    valid: list[dict] = field(default_factory=list)          # rows that can be saved (ids already resolved)
    errors: list[dict] = field(default_factory=list)         # {"row": n, "error": "..."}
    new_shifts: dict = field(default_factory=dict)           # (organization_id, shift name lower) -> (name, start, end)
    total: int = 0

    @property
    def attendance_rows(self) -> list[dict]:
        return [r for r in self.valid if r["att"]]

    @property
    def already_exist(self) -> int:
        return sum(1 for r in self.attendance_rows if r["exists"])

    @property
    def shift_assignments(self) -> int:
        return sum(1 for r in self.valid if r["shift_key"])

    def per_organization(self) -> list[dict]:
        """One summary line per organization (this is the small table the assistant shows)."""
        table: dict[str, dict] = {}
        for r in self.valid:
            t = table.setdefault(r["org_name"], {"organization": r["org_name"], "valid_rows": 0, "attendance_rows": 0, "shift_assignments": 0, "invalid_rows": 0})
            t["valid_rows"] += 1
            t["attendance_rows"] += 1 if r["att"] else 0
            t["shift_assignments"] += 1 if r["shift_key"] else 0
        for e in self.errors:
            t = table.setdefault(e.get("organization") or "(unknown organization)", {"organization": e.get("organization") or "(unknown organization)",
                                                                                      "valid_rows": 0, "attendance_rows": 0, "shift_assignments": 0, "invalid_rows": 0})
            t["invalid_rows"] += 1
        return sorted(table.values(), key=lambda t: t["organization"])


def validate(db: Session, rows: list[dict]) -> Plan:
    """Check every row against the real data. Nothing is written. Bad rows are listed in plan.errors and skipped."""
    plan = Plan(total=len(rows))
    orgs = {_norm(o.name): o for o in db.scalars(select(Organization))}
    org_ids = {o.id for o in orgs.values()}
    # Lookup tables are loaded ONCE for the whole file, not once per row.
    employees = {(e.organization_id, e.email.lower()): e for e in db.scalars(
        select(Employee).where(Employee.organization_id.in_(org_ids), Employee.is_deleted.is_(False)))} if org_ids else {}
    shifts = {(s.organization_id, _norm(s.name)): s for s in db.scalars(select(Shift).where(Shift.organization_id.in_(org_ids)))} if org_ids else {}
    seen: set[tuple[int, date]] = set()

    def fail(row: dict, message: str, org_name: Optional[str] = None):
        plan.errors.append({"row": row["_row"], "organization": org_name or row.get("organization") or None, "error": message})

    for row in rows:
        org = orgs.get(_norm(row["organization"]))
        if org is None:
            fail(row, f"Unknown organization '{row['organization']}'.", org_name=None)
            continue
        if not org.is_active:
            fail(row, f"Organization '{org.name}' is inactive.", org.name)
            continue
        employee = employees.get((org.id, row["employee_email"].lower()))
        if employee is None:
            fail(row, f"No employee with email '{row['employee_email']}' in {org.name}.", org.name)
            continue

        # ---- shift part -------------------------------------------------------------------------
        shift_key, existing_shift, shift_times = None, None, None
        try:
            if row["shift"]:
                shift_key = (org.id, _norm(row["shift"]))
                existing_shift = shifts.get(shift_key)
                if existing_shift:
                    shift_times = existing_shift.start_time
                elif row["shift_start"] and row["shift_end"]:
                    start, end = _parse_time(row["shift_start"]), _parse_time(row["shift_end"])
                    known = plan.new_shifts.get(shift_key)
                    if known and (known[1], known[2]) != (start, end):
                        raise ValueError(f"Shift '{row['shift']}' is given with two different start/end times in this file.")
                    plan.new_shifts[shift_key] = (row["shift"], start, end)
                    shift_times = start
                else:
                    raise ValueError(f"Shift '{row['shift']}' does not exist in {org.name}. Add shift_start and shift_end to create it.")
            elif row["shift_start"] or row["shift_end"]:
                raise ValueError("shift_start / shift_end need a shift name.")

            # ---- attendance part ----------------------------------------------------------------
            att = None
            if row["date"] or row["check_in"] or row["check_out"] or row["status"]:
                if not row["date"]:
                    raise ValueError("date is required when check_in, check_out or status is given.")
                day = _parse_date(row["date"])
                check_in = _parse_time(row["check_in"]) if row["check_in"] else None
                check_out = _parse_time(row["check_out"]) if row["check_out"] else None
                if check_in and check_out and check_out < check_in:
                    raise ValueError("check_out is earlier than check_in.")
                status = row["status"].strip().lower()
                if status and status not in STATUSES:
                    raise ValueError(f"status '{row['status']}' is not valid (use present, late, absent or leave).")
                if not status:
                    if not check_in:
                        raise ValueError("Give a status, or a check_in time so the status can be worked out.")
                    # Status from the shift: later than shift start + grace = late (same rule as live check-in).
                    start_time = shift_times
                    if start_time is None and employee.shift_id:
                        current = db.get(Shift, employee.shift_id)
                        start_time = current.start_time if current else None
                    deadline = (datetime.combine(day, start_time) + timedelta(minutes=LATE_GRACE_MINUTES)).time() if start_time else None
                    status = "late" if deadline and check_in > deadline else "present"
                if (employee.id, day) in seen:
                    raise ValueError(f"This employee already has a row for {day} earlier in the file.")
                seen.add((employee.id, day))
                att = {"date": day, "status": status,
                       "check_in": _local_to_utc_naive(day, check_in) if check_in else None,
                       "check_out": _local_to_utc_naive(day, check_out) if check_out else None}
            if att is None and shift_key is None:
                raise ValueError("Nothing to import in this row (no shift and no attendance data).")
        except ValueError as e:
            fail(row, str(e), org.name)
            continue

        exists = bool(att and db.scalar(select(Attendance.id).where(Attendance.employee_id == employee.id, Attendance.date == att["date"])))
        plan.valid.append({"row": row["_row"], "organization_id": org.id, "org_name": org.name, "employee_id": employee.id,
                           "employee_email": employee.email, "shift_key": shift_key, "existing_shift_id": existing_shift.id if existing_shift else None,
                           "att": att, "exists": exists})
    return plan


# ----------------------------------------------------------------------------------------------
# 4. save
# ----------------------------------------------------------------------------------------------
def apply(db: Session, plan: Plan, actor: User, overwrite: bool = False) -> dict:
    """Write the valid rows in ONE transaction. Existing attendance for the same employee+day is skipped, or replaced when overwrite=True."""
    created_shift_ids: dict = {}
    for key, (name, start, end) in plan.new_shifts.items():
        shift = Shift(organization_id=key[0], name=name, start_time=start, end_time=end)
        db.add(shift)
        db.flush()                                               # gives the new shift its id
        created_shift_ids[key] = shift.id

    inserted = updated = skipped = assigned = 0
    per_org: dict[int, dict] = {}
    for r in plan.valid:
        counts = per_org.setdefault(r["organization_id"], {"organization": r["org_name"], "attendance_added": 0, "attendance_updated": 0,
                                                           "attendance_skipped": 0, "shifts_assigned": 0})
        if r["shift_key"]:
            shift_id = r["existing_shift_id"] or created_shift_ids[r["shift_key"]]
            employee = db.get(Employee, r["employee_id"])
            if employee.shift_id != shift_id:
                employee.shift_id = shift_id
                assigned += 1
                counts["shifts_assigned"] += 1
        if r["att"]:
            att = r["att"]
            current = db.scalar(select(Attendance).where(Attendance.employee_id == r["employee_id"], Attendance.date == att["date"]))
            if current is None:
                db.add(Attendance(organization_id=r["organization_id"], employee_id=r["employee_id"], date=att["date"],
                                  check_in=att["check_in"], check_out=att["check_out"], status=att["status"]))
                inserted += 1
                counts["attendance_added"] += 1
            elif overwrite:
                current.check_in, current.check_out, current.status = att["check_in"], att["check_out"], att["status"]
                updated += 1
                counts["attendance_updated"] += 1
            else:
                skipped += 1
                counts["attendance_skipped"] += 1

    # One audit row per organization so the change history shows who loaded what.
    for org_id, counts in per_org.items():
        record_audit(db, actor, organization_id=org_id, action="import", entity_type="attendance_import", entity_id=org_id, details=counts)
    db.commit()
    return {"attendance_added": inserted, "attendance_updated": updated, "attendance_skipped_existing": skipped,
            "shifts_created": len(created_shift_ids), "shifts_assigned": assigned, "rows_not_imported": len(plan.errors),
            "rows": sorted(per_org.values(), key=lambda c: c["organization"])}
