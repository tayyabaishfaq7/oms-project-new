"""Location-event ingestion: validate -> clean -> de-duplicate -> bulk insert -> checkpoint.

Used by both entry points:
  * POST /tracking/events*        (small JSON batches / real-time devices)
  * POST /tracking/ingest/csv     (big historical file, then daily incremental files)

Rules (the "incremental loading" idea):
  * Never reload old data. Every event has an `event_id`; an event_id that already exists in this
    organization is counted as a duplicate and skipped, so re-sending a file or retrying a failed batch is safe
    (this property is called idempotency).
  * Late or out-of-order events are accepted; analytics sorts by timestamp.
  * Every batch writes an IngestionRun row (rows read / inserted / duplicate / rejected + watermark).
"""
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.core.config import TRACKING_REQUIRE_CONSENT
from app.models import Employee, IngestionRun, Location, LocationEvent, TrackingConsent

# How a location can be detected.
ALLOWED_SOURCES = {"gps", "wifi", "beacon", "qr", "rfid", "manual"}
ALLOWED_STATUS = {"valid", "rejected"}
# Batch sizes: how many rows go into one bulk INSERT and how many ids are checked per 'already exists?' query.
CHUNK = 2000          # rows per bulk INSERT
LOOKUP_CHUNK = 500    # ids per "already exists?" query (SQLite allows only ~999 parameters)
# Events more than 5 minutes in the future are rejected (clock errors).
FUTURE_TOLERANCE = timedelta(minutes=5)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance in metres between two GPS points (great-circle formula)."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dlmb = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def resolve_location(locations: Iterable[Location], lat: float, lon: float) -> Optional[int]:
    """Geofencing: the nearest location whose radius contains the point, else None."""
    best, best_d = None, None
    for loc in locations:
        if loc.latitude is None or loc.longitude is None or not loc.radius_m:
            continue
        d = haversine_m(lat, lon, loc.latitude, loc.longitude)
        if d <= loc.radius_m and (best_d is None or d < best_d):
            best, best_d = loc.id, d
    return best


# Accept datetime objects or ISO strings (with or without timezone) and return naive UTC (the DB format).
def _naive_utc(value: Any) -> Optional[datetime]:
    """Any datetime / ISO string -> naive UTC datetime (how the DB stores times). None if it cannot be parsed."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        try:                                                    # pandas Timestamp
            value = value.to_pydatetime()
        except AttributeError:
            return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


# Parse an optional number; empty/NaN -> None, text -> ValueError.
def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        raise ValueError("not a number")
    if math.isnan(f):
        return None
    return f


# THE ingestion pipeline: validate each row -> clean -> drop duplicates -> bulk insert -> write a checkpoint row.
def ingest_events(db: Session, organization_id: int, records: list[dict], source_name: str = "api",
                  require_consent: Optional[bool] = None, log_run: bool = True) -> dict:
    """Validate and load `records` into location_events for ONE organization. Returns a summary dict."""
    require_consent = TRACKING_REQUIRE_CONSENT if require_consent is None else require_consent
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rejected: dict[str, int] = {}
    samples: list[str] = []

    def reject(reason: str, row_no: int) -> None:
        rejected[reason] = rejected.get(reason, 0) + 1
        if len(samples) < 10:
            samples.append(f"row {row_no}: {reason}")

    # Lookup tables loaded ONCE per batch (employees, locations, consenting employees), not once per row.
    employees = {e.id: e.department_id for e in db.scalars(
        select(Employee).where(Employee.organization_id == organization_id, Employee.is_deleted.is_(False)))}
    locations = db.scalars(select(Location).where(Location.organization_id == organization_id)).all()
    location_ids = {loc.id for loc in locations}
    consenting = {c.employee_id for c in db.scalars(select(TrackingConsent).where(
        TrackingConsent.organization_id == organization_id, TrackingConsent.consented.is_(True)))}

    # Rows that passed every check. Keyed by event_id, which also removes duplicates inside the same batch.
    clean: dict[str, dict] = {}                 # event_id -> row (also removes duplicates inside the batch)
    in_batch_duplicates = 0
    for n, rec in enumerate(records, start=1):
        # Validation: each check below rejects the row (counted + a sample message) or lets it continue to the next check.
        event_id = str(rec.get("event_id") or "").strip()
        if not event_id or len(event_id) > 64:
            reject("missing or too long event_id", n)
            continue
        try:
            employee_id = int(rec.get("employee_id"))
        except (TypeError, ValueError):
            reject("invalid employee_id", n)
            continue
        if employee_id not in employees:
            reject("employee not found in this organization", n)
            continue
        # Privacy: no consent -> no tracking.
        if require_consent and employee_id not in consenting:
            reject("employee has not consented to tracking", n)
            continue
        ts = _naive_utc(rec.get("timestamp"))
        if ts is None:
            reject("invalid timestamp", n)
            continue
        if ts > now + FUTURE_TOLERANCE:
            reject("timestamp is in the future", n)
            continue
        try:
            lat, lon, acc = _num(rec.get("latitude")), _num(rec.get("longitude")), _num(rec.get("accuracy_m"))
        except ValueError:
            reject("latitude/longitude/accuracy is not a number", n)
            continue
        if (lat is None) != (lon is None) or (lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180)):
            reject("invalid latitude/longitude", n)
            continue
        if acc is not None and acc < 0:
            reject("negative accuracy", n)
            continue
        source = str(rec.get("source") or "gps").strip().lower()
        if source not in ALLOWED_SOURCES:
            reject("unknown source", n)
            continue
        location_id = rec.get("location_id")
        if location_id in (None, "") or (isinstance(location_id, float) and math.isnan(location_id)):
            location_id = None
        else:
            try:
                location_id = int(location_id)
            except (TypeError, ValueError):
                reject("invalid location_id", n)
                continue
            if location_id not in location_ids:
                reject("location not found in this organization", n)
                continue
        # No place given but GPS present: find the place by geofence (nearest location whose radius contains the point).
        if location_id is None and lat is not None:
            location_id = resolve_location(locations, lat, lon)        # geofence lookup
        if event_id in clean:
            in_batch_duplicates += 1
            continue
        clean[event_id] = dict(
            event_id=event_id, organization_id=organization_id, employee_id=employee_id,
            department_id=employees[employee_id], location_id=location_id, latitude=lat, longitude=lon,
            timestamp=ts, received_at=now, accuracy_m=acc, source=source, event_status="valid")

    # Skip events that are already stored (idempotent re-load).
    ids = list(clean)
    existing: set[str] = set()
    for i in range(0, len(ids), LOOKUP_CHUNK):
        part = ids[i:i + LOOKUP_CHUNK]
        existing.update(db.scalars(select(LocationEvent.event_id).where(
            LocationEvent.organization_id == organization_id, LocationEvent.event_id.in_(part))))
    new_rows = [row for eid, row in clean.items() if eid not in existing]

    for i in range(0, len(new_rows), CHUNK):
        db.execute(insert(LocationEvent), new_rows[i:i + CHUNK])         # one bulk INSERT per chunk (fast)

    duplicates = len(existing) + in_batch_duplicates
    # Watermark = newest event time loaded; a checkpoint for incremental loading.
    watermark = max((r["timestamp"] for r in new_rows), default=None)
    run_id = None
    if log_run:                                  # the CSV endpoint logs ONE run for the whole file instead
        run = IngestionRun(
            organization_id=organization_id, source_name=source_name[:200], rows_read=len(records),
            rows_inserted=len(new_rows), rows_duplicate=duplicates, rows_rejected=sum(rejected.values()),
            watermark=watermark, status="completed")
        db.add(run)
        db.flush()
        run_id = run.id
    db.commit()
    return {
        "ingestion_id": run_id, "source": source_name, "rows_read": len(records), "inserted": len(new_rows),
        "duplicates_skipped": duplicates, "rejected": sum(rejected.values()), "rejected_reasons": rejected,
        "rejected_samples": samples, "watermark": watermark.isoformat() if watermark else None,
    }
