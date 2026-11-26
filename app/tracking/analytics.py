"""Location analytics: current location, history, dwell time (time spent per location), occupancy.

All functions take `organization_id` (None = every organization, only for the read-only superadmin AI agent).
Times are stored in the DB as naive UTC; helpers here convert to the organization's local timezone for display.

Dwell-time algorithm (pandas):
  1. load the employee's valid events in [start, end) ordered by timestamp
  2. next_ts = the timestamp of the following event (shift(-1)); for the last event: min(now, end)
  3. gap = next_ts - ts   (how long until we heard from the employee again)
  4. counted = min(gap, TRACKING_MAX_GAP_MINUTES); the rest of the gap is a *tracking gap* (unknown), NOT time at the location
  5. group by location -> minutes, visits
"""
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import TIMEZONE, TRACKING_CURRENT_MINUTES, TRACKING_MAX_GAP_MINUTES
from app.models import Department, Employee, Location, LocationEvent, Organization

LOCAL_TZ = ZoneInfo(TIMEZONE)
# Label used when an event is not inside any known location.
UNKNOWN = "Unknown location"


# Current time as naive UTC (database format).
def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_local(dt: Optional[datetime]) -> Optional[str]:
    """Naive UTC datetime -> 'YYYY-MM-DD HH:MM' in the organization's timezone."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")


def local_day_range(day: Optional[date] = None) -> tuple[datetime, datetime]:
    """A local calendar day -> (start, end) as naive UTC datetimes. Default: today (local)."""
    day = day or datetime.now(LOCAL_TZ).date()
    start = datetime.combine(day, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    return start, start + timedelta(days=1)


def _coord(own: Optional[float], fallback: Optional[float]) -> Optional[float]:
    """The event's own GPS value, else the centre of its location (beacon / QR events have no GPS)."""
    return own if own is not None else fallback


# organization_id=None means 'all organizations' (superadmin AI agent only).
def _scope(stmt, organization_id: Optional[int]):
    return stmt if organization_id is None else stmt.where(LocationEvent.organization_id == organization_id)


# --------------------------------------------------------------------------- current location / history
def current_location(db: Session, organization_id: Optional[int], employee_id: int, now: Optional[datetime] = None) -> Optional[dict]:
    """The employee's latest valid event (None if never tracked). `state`: current (recent) or last_seen (old)."""
    now = now or utc_now()
    stmt = (select(LocationEvent, Location, Employee.full_name)
            .join(Employee, Employee.id == LocationEvent.employee_id)
            .outerjoin(Location, Location.id == LocationEvent.location_id)
            .where(LocationEvent.employee_id == employee_id, LocationEvent.event_status == "valid")
            .order_by(LocationEvent.timestamp.desc()).limit(1))
    row = db.execute(_scope(stmt, organization_id)).first()
    if not row:
        return None
    ev, place, emp_name = row
    minutes_ago = max(0, int((now - ev.timestamp).total_seconds() // 60))
    return {
        "employee_id": ev.employee_id, "employee": emp_name, "location": place.name if place else UNKNOWN,
        "latitude": _coord(ev.latitude, place.latitude if place else None),
        "longitude": _coord(ev.longitude, place.longitude if place else None),
        "last_detected_utc": ev.timestamp.isoformat(), "last_detected": to_local(ev.timestamp),
        "minutes_ago": minutes_ago, "source": ev.source,
        "state": "current" if minutes_ago <= TRACKING_CURRENT_MINUTES else "last_seen",
    }


# Raw location events of one employee in [start, end), newest first.
def history(db: Session, organization_id: Optional[int], employee_id: int, start: datetime, end: datetime, limit: int = 200) -> list[dict]:
    stmt = (select(LocationEvent, Location.name)
            .outerjoin(Location, Location.id == LocationEvent.location_id)
            .where(LocationEvent.employee_id == employee_id, LocationEvent.event_status == "valid",
                   LocationEvent.timestamp >= start, LocationEvent.timestamp < end)
            .order_by(LocationEvent.timestamp.desc()).limit(limit))
    return [{
        "event_id": ev.event_id, "location": name or UNKNOWN, "timestamp": ev.timestamp.isoformat(),
        "time": to_local(ev.timestamp), "latitude": ev.latitude, "longitude": ev.longitude,
        "accuracy_m": ev.accuracy_m, "source": ev.source,
    } for ev, name in db.execute(_scope(stmt, organization_id)).all()]


# --------------------------------------------------------------------------- dwell time (pandas)
# Load the needed events into a pandas DataFrame (employee, time, location name).
def _events_frame(db: Session, organization_id: Optional[int], start: datetime, end: datetime,
                  employee_id: Optional[int] = None, department_id: Optional[int] = None) -> pd.DataFrame:
    stmt = (select(LocationEvent.employee_id, LocationEvent.timestamp, func.coalesce(Location.name, UNKNOWN).label("location"))
            .outerjoin(Location, Location.id == LocationEvent.location_id)
            .where(LocationEvent.event_status == "valid", LocationEvent.timestamp >= start, LocationEvent.timestamp < end))
    if employee_id is not None:
        stmt = stmt.where(LocationEvent.employee_id == employee_id)
    if department_id is not None:
        stmt = stmt.where(LocationEvent.department_id == department_id)
    rows = db.execute(_scope(stmt, organization_id)).all()
    df = pd.DataFrame(rows, columns=["employee_id", "timestamp", "location"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


def compute_durations(df: pd.DataFrame, end: datetime, now: datetime, max_gap_minutes: int = TRACKING_MAX_GAP_MINUTES) -> pd.DataFrame:
    """Adds columns: next_ts, counted_min (time at the location), gap_min (unknown time after the last update)."""
    if df.empty:
        return df.assign(next_ts=pd.NaT, counted_min=0.0, gap_min=0.0)
    df = df.sort_values(["employee_id", "timestamp"]).reset_index(drop=True)
    df = df.drop_duplicates(["employee_id", "timestamp"], keep="last")        # same instant twice = one event
    limit = pd.Timestamp(min(now, end))                                       # the last event can only run until now/end
    df["next_ts"] = df.groupby("employee_id")["timestamp"].shift(-1).fillna(limit)
    gap = (df["next_ts"] - df["timestamp"]).dt.total_seconds().clip(lower=0) / 60
    df["counted_min"] = gap.clip(upper=max_gap_minutes)
    df["gap_min"] = gap - df["counted_min"]
    return df


# Time spent per location by ONE employee + merged timeline + chart data.
def dwell_time(db: Session, organization_id: Optional[int], employee_id: int, start: datetime, end: datetime,
               now: Optional[datetime] = None) -> dict:
    """Time spent per location for ONE employee, with a merged timeline and chart-ready data."""
    now = now or utc_now()
    df = compute_durations(_events_frame(db, organization_id, start, end, employee_id=employee_id), end, now)
    out = {"employee_id": employee_id, "from": to_local(start), "to": to_local(end), "events": int(len(df)),
           "tracked_minutes": 0.0, "gap_minutes": 0.0, "locations": [], "timeline": [],
           "chart": {"type": "bar", "x": [], "y_hours": [], "title": "Time spent per location (hours)"}}
    if df.empty:
        return out
    # a "visit" = a run of consecutive events at the same location
    # Number each run of consecutive events at the same place (a 'visit'): the counter increases whenever the place changes.
    df["run"] = (df["location"] != df["location"].shift()).cumsum()
    per_loc = df.groupby("location").agg(minutes=("counted_min", "sum"), visits=("run", "nunique")).sort_values("minutes", ascending=False)
    out["locations"] = [{"location": name, "minutes": round(float(r.minutes), 1), "hours": round(float(r.minutes) / 60, 2),
                         "visits": int(r.visits)} for name, r in per_loc.iterrows()]
    out["tracked_minutes"] = round(float(df["counted_min"].sum()), 1)
    out["gap_minutes"] = round(float(df["gap_min"].sum()), 1)
    out["chart"]["x"] = [x["location"] for x in out["locations"]]
    out["chart"]["y_hours"] = [x["hours"] for x in out["locations"]]
    for _, g in df.groupby("run", sort=True):
        first, last = g.iloc[0], g.iloc[-1]
        stop = last["timestamp"] + pd.Timedelta(minutes=float(last["counted_min"]))
        out["timeline"].append({"location": first["location"], "start": to_local(first["timestamp"].to_pydatetime()),
                                "end": to_local(stop.floor("s").to_pydatetime()), "minutes": round(float(g["counted_min"].sum()), 1)})
    return out


# Same calculation for everybody (or one department): hours, distinct employees and visits per location.
def org_dwell_time(db: Session, organization_id: Optional[int], start: datetime, end: datetime,
                   department_id: Optional[int] = None, now: Optional[datetime] = None, limit: int = 50) -> list[dict]:
    """Time spent per location by ALL employees (optionally one department): hours, distinct employees, visits."""
    now = now or utc_now()
    df = compute_durations(_events_frame(db, organization_id, start, end, department_id=department_id), end, now)
    if df.empty:
        return []
    df["run"] = ((df["location"] != df["location"].shift()) | (df["employee_id"] != df["employee_id"].shift())).cumsum()
    g = df.groupby("location").agg(minutes=("counted_min", "sum"), employees=("employee_id", "nunique"),
                                   visits=("run", "nunique")).sort_values("minutes", ascending=False).head(limit)
    return [{"location": name, "hours": round(float(r.minutes) / 60, 2), "employees": int(r.employees), "visits": int(r.visits)}
            for name, r in g.iterrows()]


# --------------------------------------------------------------------------- occupancy
# Subquery picks each employee's newest event inside the time window; joins add names. Result = who is where right now.
def occupancy(db: Session, organization_id: Optional[int], location_id: Optional[int] = None, minutes: int = TRACKING_CURRENT_MINUTES,
              now: Optional[datetime] = None, limit: int = 200) -> list[dict]:
    """Who is in each location right now: each employee's latest valid event of the last `minutes`."""
    now = now or utc_now()
    cutoff = now - timedelta(minutes=minutes)
    latest = _scope(select(LocationEvent.employee_id.label("eid"), func.max(LocationEvent.timestamp).label("ts"))
                    .where(LocationEvent.event_status == "valid", LocationEvent.timestamp >= cutoff)
                    .group_by(LocationEvent.employee_id), organization_id).subquery()
    stmt = (select(LocationEvent, Location, Employee.full_name, Department.name, Organization.name)
            .join(latest, (LocationEvent.employee_id == latest.c.eid) & (LocationEvent.timestamp == latest.c.ts))
            .join(Employee, Employee.id == LocationEvent.employee_id)
            .join(Organization, Organization.id == Employee.organization_id)
            .outerjoin(Department, Department.id == Employee.department_id)
            .outerjoin(Location, Location.id == LocationEvent.location_id)
            .where(LocationEvent.event_status == "valid"))
    if location_id is not None:
        stmt = stmt.where(LocationEvent.location_id == location_id)
    seen, rows = set(), []
    for ev, place, emp, dept, org in db.execute(_scope(stmt, organization_id).order_by(Employee.full_name)).all():
        if ev.employee_id in seen:                                            # two events at the very same instant
            continue
        seen.add(ev.employee_id)
        rows.append({"employee_id": ev.employee_id, "employee": emp, "organization": org, "department": dept,
                     "location": place.name if place else UNKNOWN, "location_id": ev.location_id,
                     "latitude": _coord(ev.latitude, place.latitude if place else None),
                     "longitude": _coord(ev.longitude, place.longitude if place else None),
                     "last_detected": to_local(ev.timestamp), "minutes_ago": max(0, int((now - ev.timestamp).total_seconds() // 60))})
        if len(rows) >= limit:
            break
    return rows


# --------------------------------------------------------------------------- search + map
def search_employees(db: Session, organization_id: Optional[int], query: str, limit: int = 10) -> list[dict]:
    """Search employees by name / email and attach each one's latest location (the 'search tool')."""
    q = f"%{query.strip()}%"
    stmt = (select(Employee.id, Employee.full_name, Employee.email, Employee.organization_id, Department.name.label("department"))
            .outerjoin(Department, Department.id == Employee.department_id)
            .where(Employee.is_deleted.is_(False), (Employee.full_name.ilike(q)) | (Employee.email.ilike(q))))
    if organization_id is not None:
        stmt = stmt.where(Employee.organization_id == organization_id)
    out = []
    for r in db.execute(stmt.order_by(Employee.full_name).limit(limit)).all():
        cur = current_location(db, r.organization_id, r.id)
        out.append({"employee_id": r.id, "employee": r.full_name, "email": r.email, "department": r.department,
                    "location": cur["location"] if cur else None, "last_detected": cur["last_detected"] if cur else None,
                    "minutes_ago": cur["minutes_ago"] if cur else None,
                    "state": cur["state"] if cur else "no_data",
                    "latitude": cur["latitude"] if cur else None, "longitude": cur["longitude"] if cur else None})
    return out


def map_data(db: Session, organization_id: int, employee_ids: Optional[list[int]] = None, minutes: int = TRACKING_CURRENT_MINUTES,
             now: Optional[datetime] = None) -> dict:
    """Everything a map needs: the organization's locations (with geofence radius and head-count) and where people are.
    Without employee_ids: everyone seen in the last `minutes`. With employee_ids: exactly those people (highlighted),
    even when their last update is old (state = last_seen)."""
    now = now or utc_now()
    places = db.scalars(select(Location).where(Location.organization_id == organization_id).order_by(Location.name)).all()
    people = occupancy(db, organization_id, minutes=minutes, now=now, limit=500)
    for p in people:
        p["state"] = "current"
        p["highlight"] = False
    if employee_ids:
        wanted = set(employee_ids)
        people = [p for p in people if p["employee_id"] in wanted]
        have = {p["employee_id"] for p in people}
        for eid in wanted - have:
            cur = current_location(db, organization_id, eid, now=now)
            if cur:
                people.append({"employee_id": eid, "employee": cur["employee"], "location": cur["location"], "latitude": cur["latitude"],
                               "longitude": cur["longitude"], "last_detected": cur["last_detected"], "minutes_ago": cur["minutes_ago"],
                               "state": cur["state"], "department": None})
        for p in people:
            p["highlight"] = True
    # people without any coordinates cannot be drawn; a searched (highlighted) person is still returned so the UI can say so
    people = [p for p in people if p["highlight"] or (p["latitude"] is not None and p["longitude"] is not None)]
    count: dict[str, int] = {}
    for p in people:
        count[p["location"]] = count.get(p["location"], 0) + 1
    return {
        "locations": [{"id": l.id, "name": l.name, "kind": l.kind, "latitude": l.latitude, "longitude": l.longitude,
                       "radius_m": l.radius_m, "people": count.get(l.name, 0)} for l in places if l.latitude is not None and l.longitude is not None],
        "people": [{k: p.get(k) for k in ("employee_id", "employee", "department", "location", "latitude", "longitude",
                                          "last_detected", "minutes_ago", "state", "highlight")} for p in people],
        "window_minutes": minutes,
    }
