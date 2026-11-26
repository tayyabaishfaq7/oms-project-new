"""Synthetic location data for development and tests (NOT real employee data).

    python -m app.seed_locations            # last 7 days for every organization
    python -m app.seed_locations --days 30
    python -m app.seed_locations --reset    # delete all location events first, then create them again

What it creates, per organization: 9 locations on a small campus map (Main Office, Reception, Meeting Room, Conference Hall, Development Lab,
Cafeteria, Server Room, Prayer Area, Parking), tracking consent for every active employee, and a realistic day for each employee on weekdays
(parking -> reception -> office -> meeting -> lab -> cafeteria -> prayer area -> lab/hall/server room -> office) with a ping every ~20 minutes. Event ids are deterministic,
so running the script twice adds nothing new (idempotent) - exactly how incremental loading should behave.
"""
import random
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import TIMEZONE
from app.models import Employee, IngestionRun, Location, LocationEvent, Organization, TrackingConsent
from app.tracking.ingestion import ingest_events

LOCAL_TZ = ZoneInfo(TIMEZONE)
# (name, kind, offset_lat, offset_lon, radius_m): a 3x3 campus grid, ~78 m between neighbours
STEP = 0.0007
PLACES = [("Main Office", "office", 0, 0, 40.0), ("Reception", "room", STEP, 0, 25.0),
          ("Meeting Room", "room", 0, STEP, 25.0), ("Conference Hall", "room", STEP, STEP, 25.0),
          ("Development Lab", "lab", -STEP, 0, 25.0), ("Cafeteria", "cafeteria", 0, -STEP, 25.0),
          ("Server Room", "room", -STEP, STEP, 25.0), ("Prayer Area", "other", STEP, -STEP, 25.0),
          ("Parking", "site", -STEP, -STEP, 25.0)]
IDX = {name: i for i, (name, *_rest) in enumerate(PLACES)}
# the day of an employee: (hour, minute, place). The 14:15 stop depends on the employee (variants)
DAY = [(8, 50, "Parking"), (9, 0, "Reception"), (9, 15, "Main Office"), (10, 0, "Meeting Room"), (11, 30, "Development Lab"),
       (13, 0, "Cafeteria"), (13, 45, "Prayer Area"), (14, 15, None), (16, 0, "Main Office")]
VARIANTS = ["Development Lab", "Conference Hall", "Server Room"]
DAY_END = (17, 0)
BASE_LAT, BASE_LON = 33.6844, 73.0479           # Islamabad; each organization is shifted a little


# Create the 9 demo places of an organization if they do not exist yet.
def _ensure_locations(db: Session, org: Organization, index: int) -> list[Location]:
    out = []
    for name, kind, dlat, dlon, radius in PLACES:
        loc = db.scalar(select(Location).where(Location.organization_id == org.id, Location.name == name))
        if not loc:
            loc = Location(organization_id=org.id, name=name, kind=kind, radius_m=radius,
                           latitude=BASE_LAT + index * 0.01 + dlat, longitude=BASE_LON + index * 0.01 + dlon)
            db.add(loc)
            db.flush()
        out.append(loc)
    return out


# Local clock time (+ small random jitter) -> naive UTC.
def _local_to_utc_naive(day: date, hour: int, minute: int, rng: random.Random, jitter: int = 10) -> datetime:
    local = datetime.combine(day, time(hour, minute), tzinfo=LOCAL_TZ) + timedelta(minutes=rng.randint(-jitter, jitter))
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def seed_locations(db: Session, days: int = 7, seed: int = 42, reset: bool = False) -> dict:
    """Create locations + consent + events. Returns totals. Safe to run repeatedly (reset=True first deletes all events)."""
    if reset:
        db.execute(delete(LocationEvent))
        db.execute(delete(IngestionRun))
        db.commit()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    today = datetime.now(LOCAL_TZ).date()
    totals = {"organizations": 0, "inserted": 0, "duplicates_skipped": 0, "rejected": 0}
    for index, org in enumerate(db.scalars(select(Organization).order_by(Organization.id)).all()):
        places = _ensure_locations(db, org, index)
        employees = db.scalars(select(Employee).where(Employee.organization_id == org.id, Employee.is_deleted.is_(False),
                                                      Employee.status == "active").order_by(Employee.id)).all()
        for emp in employees:
            if not db.scalar(select(TrackingConsent.id).where(TrackingConsent.employee_id == emp.id)):
                db.add(TrackingConsent(organization_id=org.id, employee_id=emp.id, consented=True,
                                       consented_at=now, policy_version="v1"))
        db.commit()
        records: list[dict] = []
        for emp in employees:
            rng = random.Random(f"{seed}-{emp.id}")
            for back in range(days):
                day = today - timedelta(days=back)
                if day.weekday() >= 5 and back > 0:               # weekends: nobody works (today always has data)
                    continue
                plan = [(h, mi, places[IDX[VARIANTS[emp.id % 3] if name is None else name]]) for h, mi, name in DAY]
                starts = [_local_to_utc_naive(day, h, mi, rng, jitter=3) for h, mi, _ in plan]
                stops = starts[1:] + [_local_to_utc_naive(day, *DAY_END, rng, jitter=0)]
                for (h, mi, place), start, stop in zip(plan, starts, stops):
                    ts = start
                    while ts < stop:
                        if ts <= now:                              # no events from the future
                            records.append({
                                "event_id": f"{org.id}-{emp.id}-{int(ts.replace(tzinfo=timezone.utc).timestamp())}",
                                # office pings carry only GPS (geofencing finds the location); rooms come from beacons
                                "location_id": None if place.kind == "office" else place.id,
                                "employee_id": emp.id,
                                "latitude": place.latitude + rng.uniform(-0.0001, 0.0001),
                                "longitude": place.longitude + rng.uniform(-0.0001, 0.0001),
                                "timestamp": ts, "accuracy_m": round(rng.uniform(3, 20), 1),
                                "source": "gps" if place.kind == "office" else "beacon"})
                        ts += timedelta(minutes=rng.randint(8, 14) if (stop - start) < timedelta(minutes=40) else rng.randint(15, 25))
        res = ingest_events(db, org.id, records, source_name="seed_locations")
        totals["organizations"] += 1
        for k in ("inserted", "duplicates_skipped", "rejected"):
            totals[k] += res[k]
    return totals


# Command line:  python -m app.seed_locations [--days N] [--reset]   (LOCAL/TEST DATABASES ONLY).
if __name__ == "__main__":
    from app.core.database import Base, SessionLocal, engine
    from app.core.migrations import apply_migrations
    Base.metadata.create_all(bind=engine)
    apply_migrations(engine)
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 7
    with SessionLocal() as session:
        print(seed_locations(session, days=days, reset="--reset" in sys.argv))
