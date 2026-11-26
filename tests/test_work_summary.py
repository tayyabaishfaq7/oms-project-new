"""Day-by-day work summary, chart builders, the AI tool and GET /work-summary."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import models as m
from app import work_summary as ws
from app.agents import charts
from app.agents.tools import Scope, run_tool
from tests.conftest import login


# Helper: an employee of that admin's organization who has a shift and attendance.
def worker(db, username):
    """An employee of that admin's organization who has a shift and attendance records."""
    admin = db.scalar(select(m.User).where(m.User.username == username))
    emp = db.scalar(select(m.Employee).join(m.Attendance, m.Attendance.employee_id == m.Employee.id).where(
        m.Employee.organization_id == admin.organization_id, m.Employee.shift_id.is_not(None), m.Employee.is_deleted.is_(False)))
    return admin, emp


# Helper: Scope object for an admin user.
def scope_of(user):
    return Scope(user_id=user.id, role="admin", organization_id=user.organization_id)


# ------------------------------------------------------------------ summary maths
# One row per day with correct totals and shift information.
def test_summary_rows_totals_and_shift(client, db):
    _, emp = worker(db, "ceo.nx")
    end = ws.local_today()
    s = ws.summarize(db, emp, end - timedelta(days=13), end)
    t = s["totals"]
    assert len(s["rows"]) == 14 and s["shift"]["hours"] > 0
    assert t["days_worked"] == t["days_present"] + t["days_late"]
    assert t["hours_worked"] == pytest.approx(sum(r["worked_hours"] for r in s["rows"]), abs=0.05)
    for r in s["rows"]:
        if r["status"] in ("present", "late"):
            assert r["check_in"] and r["planned_hours"] == s["shift"]["hours"]
        if date.fromisoformat(r["date"]).weekday() >= 5 and r["status"] != "present":
            assert r["status"] in ("off", "late", "present", "leave")


# Range limits are enforced; an employee without a shift is never counted absent.
def test_range_rules_and_employee_without_shift(client, db):
    _, emp = worker(db, "ceo.nx")
    with pytest.raises(ValueError):
        ws.summarize(db, emp, date(2026, 1, 1), date(2026, 6, 1))                                  # more than 62 days
    with pytest.raises(ValueError):
        ws.summarize(db, emp, date(2026, 5, 2), date(2026, 5, 1))
    noshift = db.scalar(select(m.Employee).where(m.Employee.shift_id.is_(None), m.Employee.is_deleted.is_(False)))
    s = ws.summarize(db, noshift, ws.local_today() - timedelta(days=6), ws.local_today())
    assert s["shift"] is None and s["note"] and s["totals"]["days_absent"] == 0                    # nothing expected without a shift


# ------------------------------------------------------------------ chart builders
def sample_summary():
    rows = [{"day": f"D{i}", "status": st, "worked_hours": h, "planned_hours": 8.0} for i, (st, h) in
            enumerate([("present", 8.1), ("present", 7.5), ("late", 6.2), ("absent", 0.0), ("leave", 0.0), ("off", 0.0), ("upcoming", 0.0)])]
    return {"employee": "Ali", "from": "2026-11-01", "to": "2026-11-07", "rows": rows, "shift": {"name": "General", "start": "09:00", "end": "17:00"}}


# Default chart = bars of hours worked next to the shift length, weekends/future days left out.
def test_default_chart_is_bars_of_hours_next_to_shift_length_without_off_days():
    c = charts.work_chart(sample_summary())
    assert c["type"] == "bar" and len(c["x"]) == 5                                               # off + upcoming days are left out
    assert [s["name"].split(" ")[0] for s in c["series"]] == ["Hours", "Shift"]
    assert c["x_status"] == ["P", "P", "L", "A", "V"]


# Other chart types work and an unknown chart type is rejected.
def test_histogram_pie_line_and_bad_type():
    h = charts.work_chart(sample_summary(), "histogram")
    assert h["type"] == "histogram" and sum(h["series"][0]["values"]) == 3 and h["x"][0].startswith("0-1")   # 3 worked days
    p = charts.work_chart(sample_summary(), "pie")
    assert dict(zip(p["x"], p["series"][0]["values"])) == {"Present": 2, "Late": 1, "Absent": 1, "On leave": 1}
    assert charts.work_chart(sample_summary(), "line")["type"] == "line"
    assert charts.work_chart(sample_summary(), "Histogram Chart")["type"] == "histogram"
    with pytest.raises(charts.ChartError):
        charts.work_chart(sample_summary(), "radar")


# ------------------------------------------------------------------ AI tool
# The AI tool works for one employee and for the whole team.
def test_tool_work_summary_for_one_employee_and_for_the_team(client, db):
    admin, emp = worker(db, "ceo.gv")
    sc = scope_of(admin)
    one = run_tool(db, sc, "employee_work_summary", {"employee_id": emp.id})
    assert "error" not in one and one["rows"] and one["totals"]["days_worked"] >= 1 and one["chart"]["type"] == "bar"
    assert one["employee"] == emp.full_name and one["shift"]
    for kind in ("line", "histogram", "pie"):
        out = run_tool(db, sc, "employee_work_summary", {"employee_id": emp.id, "chart_type": kind})
        assert out["chart"]["type"] == kind
    bad = run_tool(db, sc, "employee_work_summary", {"employee_id": emp.id, "chart_type": "radar"})
    assert "error" in bad and "bar" in bad["error"]
    team = run_tool(db, sc, "employee_work_summary", {"date_from": (ws.local_today() - timedelta(days=20)).isoformat()})
    assert team["rows"] and team["chart"]["type"] == "bar" and {"days_present", "hours_worked"} <= set(team["rows"][0])
    assert all(r["organization"] == team["rows"][0]["organization"] for r in team["rows"])
    assert run_tool(db, sc, "employee_work_summary", {"chart_type": "histogram"})["chart"]["type"] == "histogram"
    assert "error" in run_tool(db, sc, "employee_work_summary", {"date_from": "2026-01-01", "date_to": "2026-12-31"})


# The AI tool cannot reach employees of another organization.
def test_tool_never_shows_another_organizations_employee(client, db):
    admin, _ = worker(db, "ceo.nx")
    other = db.scalar(select(m.Employee).where(m.Employee.organization_id != admin.organization_id))
    out = run_tool(db, scope_of(admin), "employee_work_summary", {"employee_id": other.id})
    assert out["rows"] == [] and "message" in out


# headcount_by_department also returns a bar chart.
def test_headcount_tool_returns_a_bar_chart(client, db):
    admin, _ = worker(db, "ceo.ct")
    hc = run_tool(db, scope_of(admin), "headcount_by_department", {})
    assert hc["chart"]["type"] == "bar" and hc["chart"]["x"] and hc["chart"]["series"][0]["values"]


# If the user asks for a pie/line/histogram the assistant response carries that chart type.
def test_assistant_returns_the_chart_type_the_user_asked_for(client, admin_headers):
    from app.agents import runner
    from tests.conftest import FakeClient, final, tool_call
    fc = FakeClient([tool_call("employee_work_summary", {"chart_type": "histogram"}), final("Here is the histogram.")])
    runner.make_client = lambda: fc
    r = client.post("/agent/org/chat", json={"message": "Show the hours as a histogram"}, headers=admin_headers["ceo.nx"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chart"]["type"] == "histogram" and "chart" not in str(fc.calls[1]["messages"][-1]).replace("chart_type", "")
    assert "employee_work_summary" in body["tools_used"]


# ------------------------------------------------------------------ API
# GET /work-summary: admin needs employee_id, employee gets their own, superadmin is refused.
def test_work_summary_api_roles(client, db, admin_headers, super_headers):
    admin, emp = worker(db, "ceo.nx")
    h = admin_headers["ceo.nx"]
    r = client.get("/work-summary", params={"employee_id": emp.id}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["employee"] == emp.full_name and body["chart"]["type"] == "bar" and len(body["rows"]) == 14
    assert client.get("/work-summary", params={"employee_id": emp.id, "chart_type": "pie"}, headers=h).json()["chart"]["type"] == "pie"
    assert client.get("/work-summary", params={"employee_id": emp.id, "chart_type": "radar"}, headers=h).status_code == 400
    assert client.get("/work-summary", headers=h).status_code == 400                               # admin must choose an employee
    other = db.scalar(select(m.Employee).where(m.Employee.organization_id != admin.organization_id))
    assert client.get("/work-summary", params={"employee_id": other.id}, headers=h).status_code == 404
    assert client.get("/work-summary", headers=super_headers).status_code == 403
    assert client.get("/work-summary").status_code == 401
    user = db.get(m.User, emp.user_id) if emp.user_id else None
    if user:                                                                                       # an employee sees only their own summary
        eh = login(client, user.username, "employee123")
        mine = client.get("/work-summary", params={"employee_id": other.id}, headers=eh)
        assert mine.status_code == 200 and mine.json()["employee_id"] == emp.id
