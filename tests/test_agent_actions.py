"""Superadmin assistant: Excel/CSV import of attendance + shifts, creating organizations through chat, the human-confirmation guard,
and the accuracy score. (The fake LLM plays scripted replies; no key or internet is needed.)"""
import io

import pytest
from sqlalchemy import delete, func, select

from app import imports, models as m
from app.agents import actions
from app.agents.accuracy import score_answer
from app.agents.tools import Scope, tool_specs
from tests.conftest import final, tool_call

DAY = "2020-01-06"          # a day far in the past, so it never collides with the seeded attendance


# Helper: first demo organization + one of its active employees (used to build import rows).
def sample_employee(db):
    emp = db.scalars(select(m.Employee).where(m.Employee.is_deleted.is_(False), m.Employee.status == "active")).first()
    return db.get(m.Organization, emp.organization_id), emp


# Helper: CSV bytes for an upload.
def csv_bytes(*lines):
    return ("organization,employee_email,shift,shift_start,shift_end,date,check_in,check_out,status\n" + "\n".join(lines) + "\n").encode()


# Helper: upload a file through the real endpoint and return the upload id.
def upload(client, headers, content, name="sheet.csv"):
    r = client.post("/agent/super/upload", headers=headers, files={"file": (name, content, "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()["upload_id"]


# Helper: remove what a test imported so the shared demo data stays untouched for the other test files.
def cleanup_attendance(db, employee_id):
    db.execute(delete(m.Attendance).where(m.Attendance.employee_id == employee_id, m.Attendance.date <= __import__("datetime").date(2020, 12, 31)))
    db.commit()


# ------------------------------------------------------------------ accuracy score
# No tools + no figures = nothing to score; figures without tools = low; grounded figures = high; never 100.
def test_accuracy_scoring_rules():
    ask = score_answer(answer="What is the admin's email?", outputs=[], tools_used=[])
    assert ask["percent"] is None and ask["level"] == "n/a"
    memory = score_answer(answer="There are 40 employees.", outputs=[], tools_used=[])
    assert memory["level"] == "low" and memory["percent"] <= 30

    outputs = [{"rows": [{"organization": "A", "employees": 12}, {"organization": "B", "employees": 8}], "count": 2}]
    good = score_answer(answer="A has 12 and B has 8 employees.", outputs=outputs, tools_used=["org_summary"])
    assert good["level"] == "high" and good["percent"] < 100
    invented = score_answer(answer="A has 12 and B has 8, total 77 employees.", outputs=outputs, tools_used=["org_summary"])
    assert invented["percent"] < good["percent"]
    failed = score_answer(answer="Done.", outputs=[{"error": "bad"}], tools_used=["x"])
    assert failed["percent"] < good["percent"]
    truncated = score_answer(answer="12 rows", outputs=[{"rows": [{}] * 12, "count": 12, "truncated": True}], tools_used=["x"])
    assert any("row limit" in r for r in truncated["reasons"])


# Every chat answer carries the accuracy block.
def test_chat_answer_contains_accuracy(client, super_headers, fake_llm):
    fake_llm([tool_call("list_organizations", {}), final("There are 5 organizations.")])
    r = client.post("/agent/super/chat", headers=super_headers, json={"message": "how many organizations?"})
    body = r.json()["accuracy"]
    assert body["percent"] and body["level"] in {"high", "medium", "low"} and body["reasons"]


# ------------------------------------------------------------------ upload endpoint
# Only the superadmin may upload; bad files give a clear 400.
def test_upload_endpoint_rules(client, super_headers, admin_headers):
    files = {"file": ("a.csv", csv_bytes("x,y"), "text/csv")}
    assert client.post("/agent/super/upload", files=files).status_code == 401
    assert client.post("/agent/super/upload", headers=admin_headers["ceo.nx"], files=files).status_code == 403
    assert client.post("/agent/super/upload", headers=super_headers, files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 400
    no_cols = client.post("/agent/super/upload", headers=super_headers, files={"file": ("a.csv", b"name,age\nx,1\n", "text/csv")})
    assert no_cols.status_code == 400 and "organization" in no_cols.json()["detail"]
    empty = client.post("/agent/super/upload", headers=super_headers, files={"file": ("a.csv", b"organization,employee_email\n", "text/csv")})
    assert empty.status_code == 400


# A real .xlsx file works too, including Excel's own time/date cells.
def test_xlsx_is_parsed(client, super_headers, db):
    import datetime
    from openpyxl import Workbook
    org, emp = sample_employee(db)
    wb = Workbook()
    ws = wb.active
    ws.append(["Organization", "Email", "Date", "Check In", "Check Out"])
    ws.append([org.name, emp.email, datetime.date(2020, 1, 6), datetime.time(9, 5), datetime.time(17, 0)])
    buffer = io.BytesIO()
    wb.save(buffer)
    rows = imports.read_table(buffer.getvalue(), "sheet.xlsx")
    plan = imports.validate(db, rows)
    assert len(plan.valid) == 1 and not plan.errors, plan.errors
    assert plan.valid[0]["att"]["status"] in {"present", "late"}


# ------------------------------------------------------------------ validation
# Bad rows are reported with the row number and skipped; good rows stay valid.
def test_validation_reports_each_bad_row(db):
    org, emp = sample_employee(db)
    rows = imports.read_table(csv_bytes(
        f"{org.name},{emp.email},,,,{DAY},09:00,17:00,",                    # good
        f"No Such Org,{emp.email},,,,{DAY},09:00,17:00,",                   # unknown organization
        f"{org.name},nobody@nowhere.test,,,,{DAY},09:00,17:00,",            # unknown employee
        f"{org.name},{emp.email},,,,not-a-date,09:00,17:00,",               # bad date
        f"{org.name},{emp.email},,,,2020-01-07,18:00,09:00,",               # check-out before check-in
        f"{org.name},{emp.email},,,,2020-01-08,,,sleeping",                 # bad status
        f"{org.name},{emp.email},Ghost Shift,,,,,,",                        # shift does not exist and no times to create it
        f"{org.name},{emp.email},,,,{DAY},10:00,17:00,",                    # same employee+day twice in the file
    ), "x.csv")
    plan = imports.validate(db, rows)
    assert len(plan.valid) == 1
    assert sorted(e["row"] for e in plan.errors) == [3, 4, 5, 6, 7, 8, 9]


# Lateness is worked out from the shift when no status is given (same rule as a live check-in).
def test_status_is_late_when_after_shift_start_plus_grace(db):
    org, emp = sample_employee(db)
    rows = imports.read_table(csv_bytes(f"{org.name},{emp.email},Test Shift,09:00,17:00,{DAY},09:40,17:00,",
                                        f"{org.name},{emp.email},,,,2020-01-07,09:05,17:00,"), "x.csv")
    plan = imports.validate(db, rows)
    assert [r["att"]["status"] for r in plan.valid] == ["late", "present"]      # 09:40 is after 09:00 + grace, 09:05 is inside it
    assert "test shift" in {key[1] for key in plan.new_shifts}                 # the shift is created because start and end were given


# ------------------------------------------------------------------ the import through the assistant
# preview -> first import call only asks -> second call in a LATER turn writes; existing rows are skipped by default.
def test_import_needs_preview_and_confirmation_across_turns(client, super_headers, fake_llm, db):
    org, emp = sample_employee(db)
    upload_id = upload(client, super_headers, csv_bytes(f"{org.name},{emp.email},,,,{DAY},09:05,17:00,",
                                                        f"{org.name},{emp.email},,,,2020-01-07,,,absent"))
    chat = lambda msg, script: (fake_llm(script), client.post("/agent/super/chat", headers=super_headers,
                                                              json={"message": msg, "upload_id": upload_id}))[1]
    count = lambda: db.scalar(select(func.count()).select_from(m.Attendance).where(m.Attendance.employee_id == emp.id, m.Attendance.date <= __import__("datetime").date(2020, 12, 31)))
    try:
        # importing before previewing is refused
        r = chat("load it", [tool_call("import_upload", {"upload_id": upload_id}), final("Please preview first.")])
        assert r.status_code == 200 and count() == 0

        # turn 1: preview
        fc = fake_llm([tool_call("preview_upload", {"upload_id": upload_id}), final("2 rows are valid.")])
        r = client.post("/agent/super/chat", headers=super_headers, json={"message": "check my sheet", "upload_id": upload_id})
        assert upload_id in fc.calls[0]["messages"][0]["content"]                  # the model was told the id of the attachment
        assert r.json()["data"][0]["valid_rows"] == 2 and count() == 0

        # turn 2: the model calls import_upload, but the human has not confirmed yet -> nothing is written, even if it calls twice
        fake_llm([tool_call("import_upload", {"upload_id": upload_id}), tool_call("import_upload", {"upload_id": upload_id}, "toolu_2"),
                  final("Shall I import 2 rows?")])
        client.post("/agent/super/chat", headers=super_headers, json={"message": "yes import"})
        assert count() == 0

        # turn 3: the human said yes -> the same call now writes
        fake_llm([tool_call("import_upload", {"upload_id": upload_id}), final("Imported.")])
        client.post("/agent/super/chat", headers=super_headers, json={"message": "yes, confirmed"})
        assert count() == 2
        rows = db.scalars(select(m.Attendance).where(m.Attendance.employee_id == emp.id, m.Attendance.date == __import__("datetime").date(2020, 1, 6))).all()
        assert rows and rows[0].status in {"present", "late"} and rows[0].check_in is not None
        audit = db.scalar(select(m.AuditLog).where(m.AuditLog.entity_type == "attendance_import"))
        assert audit is not None and audit.actor_role == "superadmin"
        # the file is used up
        assert actions.get_upload(upload_id, db.scalar(select(m.User.id).where(m.User.role == "superadmin"))) is None
    finally:
        cleanup_attendance(db, emp.id)
        db.execute(delete(m.AuditLog).where(m.AuditLog.entity_type == "attendance_import"))
        db.commit()


# Someone else's upload id is not usable, and an organization admin has no writing tools at all.
def test_uploads_are_private_and_org_admin_has_no_writing_tools(client, super_headers, admin_headers, db):
    org, emp = sample_employee(db)
    upload_id = upload(client, super_headers, csv_bytes(f"{org.name},{emp.email},,,,{DAY},09:05,17:00,"))
    other_user_id = db.scalar(select(m.User.id).where(m.User.username == "ceo.nx"))
    assert actions.get_upload(upload_id, other_user_id) is None
    admin = db.scalar(select(m.User).where(m.User.username == "ceo.nx"))
    org_scope = Scope(user_id=admin.id, role="admin", organization_id=admin.organization_id)
    assert not {s["name"] for s in tool_specs(org_scope)} & actions.ACTION_NAMES
    assert actions.action_specs(org_scope) == []
    assert "error" in actions.run_action(db, org_scope, admin, "create_organization", {"name": "X", "admin_name": "Y", "admin_email": "y@x.com"})


# ------------------------------------------------------------------ creating an organization through chat
# duplicate check -> missing details -> confirmation -> creation; the new admin can log in with the temporary password.
def test_create_organization_through_assistant(client, super_headers, fake_llm, db):
    existing = db.scalars(select(m.Organization.name)).first()
    new_name, email = "Zeta Test Holdings", "zeta.ceo@example.com"
    try:
        # the duplicate check sees an existing name (also with different spacing / case / punctuation)
        fake_llm([tool_call("check_organization_name", {"name": existing.upper() + "  "}), final("That name is taken.")])
        r = client.post("/agent/super/chat", headers=super_headers, json={"message": f"create organization {existing}"})
        assert r.json()["data"][0]["match"] == "exact"

        # creating with a taken name is refused
        fake_llm([tool_call("create_organization", {"name": existing, "admin_name": "A", "admin_email": "a1@example.com"}), final("Taken.")])
        client.post("/agent/super/chat", headers=super_headers, json={"message": "create it"})
        assert db.scalar(select(func.count()).select_from(m.User).where(m.User.email == "a1@example.com")) == 0

        # first call: only asks for confirmation
        args = {"name": new_name, "admin_name": "Zeta Khan", "admin_email": email}
        fake_llm([tool_call("create_organization", args), final("Please confirm.")])
        client.post("/agent/super/chat", headers=super_headers, json={"message": f"{new_name}, admin Zeta Khan, {email}"})
        assert db.scalar(select(m.Organization).where(m.Organization.name == new_name)) is None

        # after the human's yes: created
        fc = fake_llm([tool_call("create_organization", args), final("Created.")])
        r = client.post("/agent/super/chat", headers=super_headers, json={"message": "yes"})
        org = db.scalar(select(m.Organization).where(m.Organization.name == new_name))
        assert org is not None
        admin = db.scalar(select(m.User).where(m.User.email == email))
        assert admin.role == "admin" and admin.organization_id == org.id and admin.must_change_password
        password = __import__("json").loads(fc.calls[-1]["messages"][-1]["content"][0]["content"])["temporary_password"]
        assert len(password) >= 12
        assert client.post("/auth/login", data={"email": email, "password": password}).status_code == 200
        assert r.json()["data"][0]["organization"] == new_name

        # asking for the same thing again is refused (name now exists)
        fake_llm([tool_call("create_organization", args), final("exists")])
        client.post("/agent/super/chat", headers=super_headers, json={"message": "again"})
        assert db.scalar(select(func.count()).select_from(m.Organization).where(m.Organization.name == new_name)) == 1
    finally:                                                   # keep the shared demo data at exactly 5 organizations
        org = db.scalar(select(m.Organization).where(m.Organization.name == new_name))
        if org:
            db.execute(delete(m.AuditLog).where(m.AuditLog.organization_id == org.id))
            db.execute(delete(m.User).where(m.User.organization_id == org.id))
            db.execute(delete(m.Organization).where(m.Organization.id == org.id))
            db.commit()
