"""Employee location tracking API (multi-organization, consent-based).

Endpoints
  Employee (own data only)
    GET  /tracking/consent/me       do I currently consent to tracking?
    PUT  /tracking/consent          grant or revoke consent
    POST /tracking/events/me        my device sends my own location events
  Organization admin (own organization only; the superadmin cannot use these - same rule as attendance)
    POST/GET /tracking/locations, PUT/DELETE /tracking/locations/{id}
    POST /tracking/events           ingest a JSON batch of events (any employee of my organization)
    POST /tracking/ingest/csv       ingest a CSV file (initial history, then daily incremental files)
    GET  /tracking/ingestions       ingestion log (what was loaded, duplicates, rejects, watermark)
    GET  /tracking/current          where is employee X now?   (?employee_id=)
    GET  /tracking/history          location history           (?employee_id=&date_from=&date_to=)
    GET  /tracking/dwell            time spent per location + timeline + chart data (?employee_id=&date_from=&date_to=)
    GET  /tracking/dwell/organization   same for all employees / one department
    GET  /tracking/occupancy        who is in which location right now
    GET  /tracking/search           search employees by name/email and see their current location (?q=)
    GET  /tracking/map              office map data: locations + people positions (?employee_id= highlights one person)
"""
from datetime import date, datetime, timedelta
from typing import Optional

import pandas as pd
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from sqlalchemy import select

from app.audit import record_audit
from app.core.config import TRACKING_MAX_BATCH
from app.core.database import DB
from app.dependencies import AdminUser, CurrentEmployee
from app.models import Employee, IngestionRun, Location, LocationEvent, TrackingConsent
from app.schemas import (ConsentIn, LocationCreate, LocationEventBatch, LocationOut, LocationUpdate, OwnLocationEventBatch)
from app.tracking import analytics
from app.tracking.ingestion import ingest_events

router = APIRouter(prefix="/tracking", tags=["Location tracking"])
# CSV files are read in chunks of this many rows so huge files never have to fit in memory.
CSV_CHUNK_ROWS = 50_000


# The employee must belong to the admin's organization (and not be deleted).
def _employee_or_404(db, organization_id: int, employee_id: int) -> Employee:
    emp = db.get(Employee, employee_id)
    if not emp or emp.organization_id != organization_id or emp.is_deleted:
        raise HTTPException(404, "Employee not found")
    return emp


# Converts local dates into a UTC [start, end) window. Default = today; maximum 93 days.
def _range(date_from: Optional[date], date_to: Optional[date]) -> tuple[datetime, datetime]:
    """Inclusive local days -> UTC [start, end). Default: today."""
    start, _ = analytics.local_day_range(date_from)
    _, end = analytics.local_day_range(date_to or date_from)
    if end <= start:
        raise HTTPException(400, "date_to must not be before date_from")
    if end - start > timedelta(days=93):
        raise HTTPException(400, "Choose a range of at most 93 days")
    return start, end


# ------------------------------------------------------------------ consent (employee)
# GET /tracking/consent/me - has the signed-in employee agreed to location tracking?
@router.get("/consent/me")
def my_consent(emp: CurrentEmployee, db: DB):
    c = db.scalar(select(TrackingConsent).where(TrackingConsent.employee_id == emp.id))
    return {"consented": bool(c and c.consented), "policy_version": c.policy_version if c else None,
            "consented_at": c.consented_at.isoformat() if c and c.consented_at else None}


# PUT /tracking/consent - employee grants or revokes consent.
@router.put("/consent")
def set_consent(data: ConsentIn, emp: CurrentEmployee, db: DB):
    now = analytics.utc_now()
    # Create the consent row on first use, then set/revoke it with a timestamp.
    c = db.scalar(select(TrackingConsent).where(TrackingConsent.employee_id == emp.id))
    if not c:
        c = TrackingConsent(organization_id=emp.organization_id, employee_id=emp.id)
        db.add(c)
    c.consented = data.consented
    if data.consented:
        c.consented_at, c.revoked_at = now, None
    else:
        c.revoked_at = now
    db.commit()
    return {"consented": c.consented}


# POST /tracking/events/me - an employee's device sends its own location events.
@router.post("/events/me", status_code=201)
def send_my_events(data: OwnLocationEventBatch, emp: CurrentEmployee, db: DB):
    """An employee's device reports its own location. The employee id is taken from the token, never from the body."""
    if len(data.events) > TRACKING_MAX_BATCH:
        raise HTTPException(413, f"At most {TRACKING_MAX_BATCH} events per request")
    # Security: the employee id is taken from the token, so a device can only report its own location.
    records = [{**e.model_dump(), "employee_id": emp.id} for e in data.events]
    return ingest_events(db, emp.organization_id, records, source_name="device")


# ------------------------------------------------------------------ locations (admin)
# POST /tracking/locations - admin adds a place (optionally with GPS centre + radius).
@router.post("/locations", response_model=LocationOut, status_code=201)
def create_location(data: LocationCreate, admin: AdminUser, db: DB):
    # Location names are unique inside an organization.
    if db.scalar(select(Location).where(Location.organization_id == admin.organization_id, Location.name == data.name.strip())):
        raise HTTPException(400, "A location with this name already exists")
    loc = Location(organization_id=admin.organization_id, **{**data.model_dump(), "name": data.name.strip()})
    db.add(loc)
    db.flush()
    record_audit(db, admin, organization_id=admin.organization_id, action="create", entity_type="location", entity_id=loc.id,
                 details={"name": loc.name})
    db.commit()
    db.refresh(loc)
    return loc


# GET /tracking/locations - admin lists the organization's places.
@router.get("/locations", response_model=list[LocationOut])
def list_locations(admin: AdminUser, db: DB):
    return db.scalars(select(Location).where(Location.organization_id == admin.organization_id).order_by(Location.name)).all()


# PUT /tracking/locations/{id} - admin edits a place.
@router.put("/locations/{location_id}", response_model=LocationOut)
def update_location(location_id: int, data: LocationUpdate, admin: AdminUser, db: DB):
    loc = db.get(Location, location_id)
    if not loc or loc.organization_id != admin.organization_id:
        raise HTTPException(404, "Location not found")
    changes = data.model_dump(exclude_unset=True)
    new_name = changes.get("name")
    if new_name and new_name.strip() != loc.name and db.scalar(select(Location).where(
            Location.organization_id == admin.organization_id, Location.name == new_name.strip())):
        raise HTTPException(400, "A location with this name already exists")
    for key, value in changes.items():
        setattr(loc, key, value.strip() if key == "name" else value)
    record_audit(db, admin, organization_id=admin.organization_id, action="update", entity_type="location", entity_id=loc.id,
                 details={"fields": sorted(changes)})
    db.commit()
    db.refresh(loc)
    return loc


# DELETE /tracking/locations/{id} - admin deletes a place (only if it has no events).
@router.delete("/locations/{location_id}", status_code=204)
def delete_location(location_id: int, admin: AdminUser, db: DB):
    loc = db.get(Location, location_id)
    if not loc or loc.organization_id != admin.organization_id:
        raise HTTPException(404, "Location not found")
    # A location that already has events cannot be deleted (would break history).
    if db.scalar(select(LocationEvent.id).where(LocationEvent.location_id == loc.id).limit(1)):
        raise HTTPException(409, "This location already has location events and cannot be deleted")
    db.delete(loc)
    record_audit(db, admin, organization_id=admin.organization_id, action="delete", entity_type="location", entity_id=loc.id,
                 details={"name": loc.name})
    db.commit()


# ------------------------------------------------------------------ ingestion (admin)
# POST /tracking/events - admin sends a small JSON batch of events for any employee.
@router.post("/events", status_code=201)
def ingest_batch(data: LocationEventBatch, admin: AdminUser, db: DB):
    """Real-time / small-batch ingestion for any employee of the admin's organization."""
    if len(data.events) > TRACKING_MAX_BATCH:
        raise HTTPException(413, f"At most {TRACKING_MAX_BATCH} events per request; use /tracking/ingest/csv for big files")
    return ingest_events(db, admin.organization_id, [e.model_dump() for e in data.events], source_name="api")


# POST /tracking/ingest/csv - upload a CSV file; safe to re-upload (existing event_ids are skipped).
@router.post("/ingest/csv", status_code=201)
def ingest_csv(admin: AdminUser, db: DB, file: UploadFile = File(...), require_consent: Optional[bool] = Query(default=None)):
    """Incremental CSV loading. Columns: event_id, employee_id (or employee_email), timestamp are required;
    optional: location_id (or location_name), latitude, longitude, accuracy_m, source.
    Re-uploading a file is safe: events whose event_id already exists are skipped (idempotent)."""
    org_id = admin.organization_id
    # Lookup tables so a CSV can use employee_email / location_name instead of ids.
    emails = {e.email.lower(): e.id for e in db.scalars(select(Employee).where(Employee.organization_id == org_id))}
    names = {loc.name.lower(): loc.id for loc in db.scalars(select(Location).where(Location.organization_id == org_id))}
    total = {"rows_read": 0, "inserted": 0, "duplicates_skipped": 0, "rejected": 0}
    reasons: dict[str, int] = {}
    samples: list[str] = []
    watermark: Optional[str] = None
    try:
        # Read the CSV chunk by chunk (pandas). dtype=str keeps values exactly as written; validation happens in ingest_events.
        reader = pd.read_csv(file.file, chunksize=CSV_CHUNK_ROWS, dtype=str, keep_default_na=False)
        for chunk in reader:
            chunk.columns = [c.strip().lower() for c in chunk.columns]
            if "event_id" not in chunk.columns or "timestamp" not in chunk.columns or not ({"employee_id", "employee_email"} & set(chunk.columns)):
                raise HTTPException(400, "CSV needs the columns: event_id, timestamp and employee_id (or employee_email)")
            chunk = chunk.rename(columns={"accuracy": "accuracy_m"})
            records = chunk.to_dict("records")
            for r in records:
                if not r.get("employee_id") and r.get("employee_email"):
                    r["employee_id"] = emails.get(r["employee_email"].strip().lower())
                if not r.get("location_id") and r.get("location_name"):
                    r["location_id"] = names.get(r["location_name"].strip().lower())
            # Validate, de-duplicate and bulk-insert this chunk (see app/tracking/ingestion.py).
            res = ingest_events(db, org_id, records, source_name=file.filename or "upload.csv",
                                require_consent=require_consent, log_run=False)
            for k in total:
                total[k] += res[k]
            for reason, n in res["rejected_reasons"].items():
                reasons[reason] = reasons.get(reason, 0) + n
            samples = (samples + res["rejected_samples"])[:10]
            if res["watermark"] and (watermark is None or res["watermark"] > watermark):
                watermark = res["watermark"]
    except HTTPException:
        raise
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as exc:
        raise HTTPException(400, f"The file is not a valid CSV: {exc}") from exc
    # ONE ingestion-log row for the whole file (totals of all chunks).
    run = IngestionRun(organization_id=org_id, source_name=(file.filename or "upload.csv")[:200], rows_read=total["rows_read"],
                       rows_inserted=total["inserted"], rows_duplicate=total["duplicates_skipped"], rows_rejected=total["rejected"],
                       watermark=datetime.fromisoformat(watermark) if watermark else None, status="completed")
    db.add(run)
    db.flush()                                                           # run.id is needed for the audit row
    record_audit(db, admin, organization_id=org_id, action="create", entity_type="location_ingestion", entity_id=run.id,
                 details={"file": file.filename, **total})
    db.commit()
    return {"ingestion_id": run.id, "source": run.source_name, **total, "rejected_reasons": reasons,
            "rejected_samples": samples, "watermark": watermark}


# GET /tracking/ingestions - log of what was loaded (rows read / inserted / duplicates / rejected).
@router.get("/ingestions")
def list_ingestions(admin: AdminUser, db: DB, limit: int = Query(default=50, ge=1, le=200)):
    runs = db.scalars(select(IngestionRun).where(IngestionRun.organization_id == admin.organization_id)
                      .order_by(IngestionRun.id.desc()).limit(limit)).all()
    return [{"id": r.id, "source": r.source_name, "rows_read": r.rows_read, "inserted": r.rows_inserted,
             "duplicates_skipped": r.rows_duplicate, "rejected": r.rows_rejected,
             "watermark": r.watermark.isoformat() if r.watermark else None, "status": r.status,
             "created_at": r.created_at.isoformat()} for r in runs]


# ------------------------------------------------------------------ search / analytics (admin)
# GET /tracking/current - where is this employee now (or last seen)?
@router.get("/current")
def get_current(employee_id: int, admin: AdminUser, db: DB):
    emp = _employee_or_404(db, admin.organization_id, employee_id)
    result = analytics.current_location(db, admin.organization_id, emp.id)
    if not result:
        raise HTTPException(404, "No location has been recorded for this employee yet")
    return result


# GET /tracking/history - raw location events of one employee in a date range.
@router.get("/history")
def get_history(employee_id: int, admin: AdminUser, db: DB, date_from: Optional[date] = None, date_to: Optional[date] = None,
                limit: int = Query(default=200, ge=1, le=1000)):
    emp = _employee_or_404(db, admin.organization_id, employee_id)
    start, end = _range(date_from, date_to)
    return {"employee_id": emp.id, "employee": emp.full_name, "events": analytics.history(db, admin.organization_id, emp.id, start, end, limit)}


# GET /tracking/dwell - time spent per location by one employee (+ timeline + chart data).
@router.get("/dwell")
def get_dwell(employee_id: int, admin: AdminUser, db: DB, date_from: Optional[date] = None, date_to: Optional[date] = None):
    emp = _employee_or_404(db, admin.organization_id, employee_id)
    start, end = _range(date_from, date_to)
    return {"employee": emp.full_name, **analytics.dwell_time(db, admin.organization_id, emp.id, start, end)}


# GET /tracking/dwell/organization - time spent per location by everybody (or one department).
@router.get("/dwell/organization")
def get_org_dwell(admin: AdminUser, db: DB, date_from: Optional[date] = None, date_to: Optional[date] = None,
                  department_id: Optional[int] = None):
    start, end = _range(date_from, date_to)
    return {"from": analytics.to_local(start), "to": analytics.to_local(end),
            "locations": analytics.org_dwell_time(db, admin.organization_id, start, end, department_id)}


# GET /tracking/occupancy - who is in which place right now.
@router.get("/occupancy")
def get_occupancy(admin: AdminUser, db: DB, location_id: Optional[int] = None, minutes: int = Query(default=60, ge=5, le=1440)):
    if location_id is not None:
        loc = db.get(Location, location_id)
        if not loc or loc.organization_id != admin.organization_id:
            raise HTTPException(404, "Location not found")
    return analytics.occupancy(db, admin.organization_id, location_id, minutes)


# GET /tracking/search - find employees by name/email and show where each one is.
@router.get("/search")
def search(admin: AdminUser, db: DB, q: str = Query(min_length=1, max_length=100)):
    """The search tool: find employees by (part of) name or email and show where each one is."""
    return analytics.search_employees(db, admin.organization_id, q)


# GET /tracking/map - data for the office map (places + people, optionally highlighting one employee).
@router.get("/map")
def get_map(admin: AdminUser, db: DB, employee_id: Optional[int] = None, minutes: int = Query(default=60, ge=5, le=1440)):
    ids = None
    if employee_id is not None:
        ids = [_employee_or_404(db, admin.organization_id, employee_id).id]
    return analytics.map_data(db, admin.organization_id, ids, minutes)
