"""Location tracking: ingestion (duplicates, consent, validation), tenant isolation, dwell-time maths, API and AI tools."""
import io
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import func, select

from app import models as m
from app.agents.tools import Scope, run_tool, tool_specs
from app.seed_locations import seed_locations
from app.tracking import analytics
from app.tracking.ingestion import haversine_m, ingest_events, resolve_location
from tests.conftest import login


# Helper: current naive UTC time.
def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture(scope="module")
# Fixture: fills the test database with demo location data once for this file.
def seeded(client):
    from app.core.database import SessionLocal
    with SessionLocal() as s:
        first = seed_locations(s, days=3)
        second = seed_locations(s, days=3)
    return first, second


def org_employee(db, username):
    admin = db.scalar(select(m.User).where(m.User.username == username))
    emp = db.scalar(select(m.Employee).where(m.Employee.organization_id == admin.organization_id, m.Employee.is_deleted.is_(False)).order_by(m.Employee.id))
    return admin, emp


# ------------------------------------------------------------------ seeding / idempotency
# Demo location data is created; running the seed again adds nothing (idempotent).
def test_seed_creates_data_and_second_run_adds_nothing(seeded):
    first, second = seeded
    assert first["inserted"] > 500 and first["rejected"] == 0
    assert second["inserted"] == 0 and second["duplicates_skipped"] >= first["inserted"]       # idempotent


# ------------------------------------------------------------------ pure maths
# Distance formula and geofence lookup (nearest location whose radius contains the point).
def test_haversine_and_geofence():
    assert haversine_m(33.0, 73.0, 33.0, 73.0) == 0
    assert 110_000 < haversine_m(33.0, 73.0, 34.0, 73.0) < 112_000                              # 1 degree latitude ~ 111 km
    locs = [m.Location(id=1, name="A", latitude=33.0, longitude=73.0, radius_m=100.0),
            m.Location(id=2, name="B", latitude=33.0005, longitude=73.0, radius_m=100.0)]
    assert resolve_location(locs, 33.0001, 73.0) == 1
    assert resolve_location(locs, 40.0, 73.0) is None


def frame(rows):
    df = pd.DataFrame(rows, columns=["employee_id", "timestamp", "location"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


# Time at a place = until the next event; the last event runs until the end of the window.
def test_dwell_durations_follow_next_event_and_last_event_runs_until_end():
    df = frame([(1, "2026-11-02 09:00", "Office"), (1, "2026-11-02 10:00", "Meeting Room"),
                (1, "2026-11-02 11:30", "Lab"), (1, "2026-11-02 12:30", "Cafeteria")])
    end = datetime(2026, 11, 2, 13, 0)
    out = analytics.compute_durations(df, end, now=end, max_gap_minutes=240)
    assert out["counted_min"].tolist() == [60, 90, 60, 30]                                      # last one: until 13:00
    assert out["gap_min"].sum() == 0


# A long silence is a tracking gap, not time spent at the location.
def test_tracking_gap_is_not_counted_as_time_at_location():
    df = frame([(1, "2026-11-02 09:00", "Office"), (1, "2026-11-02 11:00", "Office")])
    end = datetime(2026, 11, 2, 11, 10)
    out = analytics.compute_durations(df, end, now=end, max_gap_minutes=30)
    assert out["counted_min"].tolist() == [30, 10]                                              # 09:30-11:00 is a gap
    assert out["gap_min"].tolist() == [90, 0]


# Late / out-of-order / same-instant events do not break the maths.
def test_out_of_order_and_duplicate_timestamps_are_handled():
    df = frame([(1, "2026-11-02 10:00", "Lab"), (1, "2026-11-02 09:00", "Office"), (1, "2026-11-02 10:00", "Lab")])
    end = datetime(2026, 11, 2, 10, 30)
    out = analytics.compute_durations(df, end, now=end, max_gap_minutes=120)
    assert out["location"].tolist() == ["Office", "Lab"] and out["counted_min"].tolist() == [60, 30]


# ------------------------------------------------------------------ ingestion rules
# Bad rows are rejected with reasons; already-stored event_ids are skipped.
def test_ingestion_rejects_bad_rows_and_skips_duplicates(client, db, seeded):
    admin, emp = org_employee(db, "ceo.nx")
    other = db.scalar(select(m.Employee).where(m.Employee.organization_id != admin.organization_id))
    loc = db.scalar(select(m.Location).where(m.Location.organization_id == admin.organization_id))
    ts = now_utc() - timedelta(minutes=5)
    good = {"event_id": "t-good-1", "employee_id": emp.id, "location_id": loc.id, "timestamp": ts, "source": "beacon"}
    records = [good, dict(good),                                                      # duplicate inside the batch
               {**good, "event_id": "t-bad-emp", "employee_id": other.id},            # employee of another organization
               {**good, "event_id": "t-bad-ts", "timestamp": "not a date"},
               {**good, "event_id": "t-future", "timestamp": now_utc() + timedelta(days=2)},
               {**good, "event_id": "t-bad-lat", "latitude": 123.0, "longitude": 10.0},
               {**good, "event_id": "t-bad-src", "source": "telepathy"},
               {**good, "event_id": "t-bad-loc", "location_id": 999999}]
    res = ingest_events(db, admin.organization_id, records, source_name="unit-test")
    assert res["inserted"] == 1 and res["duplicates_skipped"] == 1 and res["rejected"] == 6
    again = ingest_events(db, admin.organization_id, [good], source_name="unit-test")           # retry of the same data
    assert again["inserted"] == 0 and again["duplicates_skipped"] == 1


# No consent -> events are rejected.
def test_events_without_consent_are_rejected(client, db, seeded):
    admin, emp = org_employee(db, "ceo.gv")
    c = db.scalar(select(m.TrackingConsent).where(m.TrackingConsent.employee_id == emp.id))
    c.consented = False
    db.commit()
    rec = {"event_id": "t-noconsent", "employee_id": emp.id, "timestamp": now_utc() - timedelta(minutes=1)}
    res = ingest_events(db, admin.organization_id, [rec])
    assert res["inserted"] == 0 and "employee has not consented to tracking" in res["rejected_reasons"]
    c.consented = True
    db.commit()
    assert ingest_events(db, admin.organization_id, [rec])["inserted"] == 1


# ------------------------------------------------------------------ API
# Admin endpoints for current location, dwell time, history and occupancy return sensible data.
def test_admin_current_location_dwell_history_and_occupancy(client, db, admin_headers, seeded):
    h = admin_headers["ceo.ct"]
    _, emp = org_employee(db, "ceo.ct")
    r = client.get("/tracking/current", params={"employee_id": emp.id}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["location"] and r.json()["state"] in ("current", "last_seen")
    d = client.get("/tracking/dwell", params={"employee_id": emp.id}, headers=h).json()
    assert d["events"] > 0 and d["chart"]["x"] and len(d["chart"]["x"]) == len(d["chart"]["y_hours"])
    assert d["tracked_minutes"] >= sum(x["minutes"] for x in d["locations"]) - 0.5
    hist = client.get("/tracking/history", params={"employee_id": emp.id}, headers=h).json()
    assert hist["employee"] == emp.full_name
    org = client.get("/tracking/dwell/organization", headers=h)
    assert org.status_code == 200 and isinstance(org.json()["locations"], list)
    assert client.get("/tracking/occupancy", headers=h).status_code == 200
    assert client.get("/tracking/ingestions", headers=h).json()[0]["source"]


# An admin cannot read another organization's tracking data; the superadmin is refused.
def test_tenant_isolation_and_roles(client, db, admin_headers, super_headers, seeded):
    _, emp_other = org_employee(db, "ceo.nx")
    h = admin_headers["ceo.ae"]
    assert client.get("/tracking/current", params={"employee_id": emp_other.id}, headers=h).status_code == 404
    assert client.get("/tracking/dwell", params={"employee_id": emp_other.id}, headers=h).status_code == 404
    ev = {"events": [{"event_id": "x-iso", "employee_id": emp_other.id, "timestamp": now_utc().isoformat()}]}
    r = client.post("/tracking/events", json=ev, headers=h)
    assert r.status_code == 201 and r.json()["inserted"] == 0 and r.json()["rejected"] == 1
    assert client.get("/tracking/locations", headers=super_headers).status_code == 403            # superadmin: no org data here
    assert client.get("/tracking/locations").status_code == 401
    locs = client.get("/tracking/locations", headers=h).json()
    assert locs and all(x["organization_id"] == locs[0]["organization_id"] for x in locs)


# An employee can grant consent and send only their own events.
def test_employee_consent_and_own_events(client, db, seeded):
    u = db.scalar(select(m.User).join(m.Employee, m.Employee.user_id == m.User.id).where(m.User.role == "employee"))
    eh = login(client, u.username, "employee123")
    assert client.put("/tracking/consent", json={"consented": True}, headers=eh).json()["consented"] is True
    assert client.get("/tracking/consent/me", headers=eh).json()["consented"] is True
    body = {"events": [{"event_id": "own-1", "timestamp": now_utc().isoformat(), "latitude": 33.68, "longitude": 73.05}]}
    r = client.post("/tracking/events/me", json=body, headers=eh)
    assert r.status_code == 201 and r.json()["inserted"] == 1
    assert client.put("/tracking/consent", json={"consented": False}, headers=eh).json()["consented"] is False
    body["events"][0]["event_id"] = "own-2"
    assert client.post("/tracking/events/me", json=body, headers=eh).json()["rejected"] == 1      # revoked = rejected
    client.put("/tracking/consent", json={"consented": True}, headers=eh)


# Uploading the same CSV twice inserts the rows only once.
def test_csv_incremental_ingest_is_idempotent(client, db, admin_headers, seeded):
    h = admin_headers["ceo.nx"]
    _, emp = org_employee(db, "ceo.nx")
    loc = db.scalar(select(m.Location).where(m.Location.organization_id == emp.organization_id, m.Location.name == "Development Lab"))
    t = now_utc() - timedelta(minutes=3)
    csv = "event_id,employee_email,location_name,timestamp,accuracy\n" + "\n".join(
        f"csv-{i},{emp.email},{loc.name},{(t - timedelta(minutes=i)).isoformat()},5" for i in range(3)) + "\nbad,,,,\n"
    first = client.post("/tracking/ingest/csv", files={"file": ("day1.csv", io.BytesIO(csv.encode()), "text/csv")}, headers=h)
    assert first.status_code == 201, first.text
    assert first.json()["inserted"] == 3 and first.json()["rejected"] == 1 and first.json()["watermark"]
    second = client.post("/tracking/ingest/csv", files={"file": ("day1.csv", io.BytesIO(csv.encode()), "text/csv")}, headers=h).json()
    assert second["inserted"] == 0 and second["duplicates_skipped"] == 3
    wrong = client.post("/tracking/ingest/csv", files={"file": ("x.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")}, headers=h)
    assert wrong.status_code == 400


# Create/update/delete rules for locations (unique names, cannot delete used locations).
def test_location_crud_rules(client, admin_headers):
    h = admin_headers["ceo.gv"]
    r = client.post("/tracking/locations", json={"name": "Rooftop", "kind": "site", "latitude": 33.7, "longitude": 73.1, "radius_m": 40}, headers=h)
    assert r.status_code == 201
    assert client.post("/tracking/locations", json={"name": "Rooftop"}, headers=h).status_code == 400           # duplicate name
    lid = r.json()["id"]
    assert client.put(f"/tracking/locations/{lid}", json={"radius_m": 60}, headers=h).json()["radius_m"] == 60
    assert client.delete(f"/tracking/locations/{lid}", headers=h).status_code == 204
    assert client.get("/tracking/dwell", params={"employee_id": 1, "date_from": "2026-11-05", "date_to": "2026-11-01"}, headers=h).status_code in (400, 404)


# ------------------------------------------------------------------ AI agent tools
def scope_of(db, username):
    u = db.scalar(select(m.User).where(m.User.username == username))
    return Scope(user_id=u.id, role="admin", organization_id=u.organization_id)


# AI location tools are organization-scoped and report only what is in the database.
def test_agent_location_tools_are_scoped_and_factual(db, seeded):
    scope = scope_of(db, "ceo.nx")
    _, emp = org_employee(db, "ceo.nx")
    first_name = emp.full_name.split()[0]
    cur = run_tool(db, scope, "employee_current_location", {"employee_name": first_name})
    assert "error" not in cur and cur["rows"] and all(r["organization"] == cur["rows"][0]["organization"] for r in cur["rows"])
    dw = run_tool(db, scope, "employee_dwell_time", {"employee_id": emp.id})
    assert dw["rows"] and dw["chart"]["x"] and dw["employee"] == emp.full_name
    # an employee of another organization is simply "not found"
    other = db.scalar(select(m.Employee).where(m.Employee.organization_id != scope.organization_id))
    nf = run_tool(db, scope, "employee_current_location", {"employee_id": other.id})
    assert nf["rows"] == [] and "message" in nf
    assert run_tool(db, scope, "employee_dwell_time", {"employee_id": other.id})["rows"] == []
    assert run_tool(db, scope, "who_is_in_location", {"location": "Nowhere"})["rows"] == []


# The superadmin agent can filter by organization; org agents' tool schemas have no organization parameter.
def test_super_agent_can_filter_by_organization_and_schemas(db, seeded):
    su = db.scalar(select(m.User).where(m.User.username == "superadmin"))
    scope = Scope(user_id=su.id, role="superadmin", organization_id=None)
    out = run_tool(db, scope, "employee_dwell_time", {"organization": "Green Valley"})
    assert out["rows"] and "error" not in out
    names = [s["name"] for s in tool_specs(scope)]
    assert {"employee_current_location", "employee_dwell_time", "who_is_in_location", "employee_location_history"} <= set(names)
    org_names = [s["name"] for s in tool_specs(scope_of(db, "ceo.nx"))]
    assert "employee_dwell_time" in org_names
    assert all("organization" not in s["input_schema"]["properties"] for s in tool_specs(scope_of(db, "ceo.nx")))


# ------------------------------------------------------------------ search, map, examples, more locations
# The demo data gives every organization its 9 places.
def test_every_organization_has_at_least_nine_locations(db, seeded):
    for org in db.scalars(select(m.Organization)).all():
        names = db.scalars(select(m.Location.name).where(m.Location.organization_id == org.id)).all()
        assert len(names) >= 9 and {"Main Office", "Cafeteria", "Server Room", "Parking"} <= set(names)


# /tracking/search finds an employee and shows their latest location.
def test_search_finds_employee_with_current_location(client, db, admin_headers, seeded):
    h = admin_headers["ceo.nx"]
    _, emp = org_employee(db, "ceo.nx")
    res = client.get("/tracking/search", params={"q": emp.full_name.split()[0]}, headers=h).json()
    me = next(r for r in res if r["employee_id"] == emp.id)
    assert me["location"] and me["state"] in ("current", "last_seen") and me["latitude"] is not None
    assert client.get("/tracking/search", params={"q": "zzzz-nobody"}, headers=h).json() == []
    assert client.get("/tracking/search", params={"q": ""}, headers=h).status_code == 422


# /tracking/map returns places, people and highlights the searched employee.
def test_map_endpoint_has_locations_people_and_highlight(client, db, admin_headers, seeded):
    h = admin_headers["ceo.gv"]
    _, emp = org_employee(db, "ceo.gv")
    whole = client.get("/tracking/map", headers=h).json()
    assert len(whole["locations"]) >= 9 and all(l["latitude"] is not None for l in whole["locations"])
    one = client.get("/tracking/map", params={"employee_id": emp.id}, headers=h).json()
    assert [p["employee_id"] for p in one["people"]] == [emp.id] and one["people"][0]["highlight"] is True
    assert all(p["latitude"] is not None for p in whole["people"])                               # everyone drawn has a position
    other = db.scalar(select(m.Employee).where(m.Employee.organization_id != emp.organization_id))
    assert client.get("/tracking/map", params={"employee_id": other.id}, headers=h).status_code == 404


# The office_map AI tool is organization-scoped and the assistant response includes map data.
def test_office_map_tool_scoped_and_assistant_returns_map(client, db, admin_headers, seeded):
    from tests.conftest import FakeClient, final, tool_call
    from app.agents import runner
    scope = scope_of(db, "ceo.ct")
    _, emp = org_employee(db, "ceo.ct")
    out = run_tool(db, scope, "office_map", {"employee_name": emp.full_name.split()[0]})
    assert out["map"]["locations"] and out["map"]["people"] and all(p["highlight"] for p in out["map"]["people"])
    other = db.scalar(select(m.Employee).where(m.Employee.organization_id != scope.organization_id))
    assert run_tool(db, scope, "office_map", {"employee_id": other.id})["rows"] == []
    su = db.scalar(select(m.User).where(m.User.username == "superadmin"))
    sup = Scope(user_id=su.id, role="superadmin", organization_id=None)
    assert "error" in run_tool(db, sup, "office_map", {})                                         # needs an organization
    assert run_tool(db, sup, "office_map", {"organization": "Crescent"})["map"]["locations"]
    fc = FakeClient([tool_call("office_map", {}), final("Here is the office map.")])
    runner.make_client = lambda: fc
    r = client.post("/agent/org/chat", json={"message": "Show me the office map"}, headers=admin_headers["ceo.ct"])
    assert r.status_code == 200, r.text
    assert r.json()["map"]["locations"] and "map" not in str(fc.calls[1]["messages"][-1])         # the model never sees the map data


# /agent/examples returns different suggestions for superadmin and admin.
def test_agent_examples_by_role(client, admin_headers, super_headers):
    org = client.get("/agent/examples", headers=admin_headers["ceo.nx"]).json()
    assert "Maps" in org and any("map" in q.lower() for q in org["Maps"])
    assert "Organizations" in client.get("/agent/examples", headers=super_headers).json()
