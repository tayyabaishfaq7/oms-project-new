"""
FAKE / DEMO DATA for local development and tests only: 5 organizations, 1 superadmin, and 5 admins.

Per organization it fills: departments, positions (org chart), designations, shifts, users, employees,
attendance (last ~6 weeks) and leave requests -- so every GET / PUT / DELETE in /docs and every AI-agent
question returns real-looking rows from the very first run.

* Organization 1 is the demo organization below. Organizations 2-5 are generated from BLUEPRINTS.
* This module is never called on application startup.
* Run by hand:      python -m app.seed            (add what is missing)
* Wipe + re-seed:   python -m app.seed --reset    (destructive; deletes all seeded organization data)

DEMO LOGINS
  superadmin                        superadmin / superadmin123        (sees all 5 organizations)
  admin (CEO) of each organization  see ADMIN_LOGINS below            (password admin123)
  every employee                    <username> / employee123          (e.g. bilal.ahmed)
"""
import random
import sys
from itertools import count
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app import models as m
from app.core.config import LATE_GRACE_MINUTES, TIMEZONE
from app.core.security import hash_password

LOCAL_TZ = ZoneInfo(TIMEZONE)
DEMO_PASSWORD = "employee123"
DEMO_ORG_NAME = "Orbit Demo Organization"

# ----------------------------------------------------------------------------------------------
# STATIC DATA
# ----------------------------------------------------------------------------------------------
DEPARTMENTS = {
    "Engineering": "Software development, QA and DevOps",
    "Human Resources": "Hiring, payroll and employee relations",
    "Sales": "Client acquisition and account management",
    "Marketing": "Branding, design and content",
    "Finance": "Accounts, budgeting and audits",
    "Operations": "Office, admin and logistics",
}

SHIFTS = {  # name: (start, end)
    "Morning": (time(8, 0), time(16, 0)),
    "General": (time(9, 0), time(17, 0)),
    "Evening": (time(14, 0), time(22, 0)),
}

# (department, title, level)
DESIGNATIONS = [
    ("Engineering", "Engineering Manager", "manager"),
    ("Engineering", "Tech Lead", "lead"),
    ("Engineering", "Senior Software Engineer", "senior"),
    ("Engineering", "Software Engineer", "junior"),
    ("Engineering", "QA Engineer", "junior"),
    ("Engineering", "Intern Developer", "intern"),
    ("Human Resources", "HR Manager", "manager"),
    ("Human Resources", "HR Executive", "junior"),
    ("Sales", "Sales Manager", "manager"),
    ("Sales", "Senior Sales Executive", "senior"),
    ("Sales", "Sales Executive", "junior"),
    ("Marketing", "Marketing Manager", "manager"),
    ("Marketing", "Graphic Designer", "junior"),
    ("Marketing", "Content Writer", "junior"),
    ("Finance", "Finance Manager", "manager"),
    ("Finance", "Senior Accountant", "senior"),
    ("Operations", "Operations Manager", "manager"),
    ("Operations", "Office Coordinator", "junior"),
]

# ORG-WIDE positions (no department): title, rank, reports_to
ORG_POSITIONS = [
    ("Chairman", 1, None),
    ("CEO", 2, "Chairman"),
    ("General Manager", 3, "CEO"),
]

# DEPARTMENT positions: (department, title, reports_to) -- reports_to is an org-wide title or
# a title in the same department. Rank is computed from the parent (parent.rank + 1).
DEPT_POSITIONS = [
    ("Engineering", "Engineering Manager", "General Manager"),
    ("Engineering", "Tech Lead", "Engineering Manager"),
    ("Engineering", "Software Engineer", "Tech Lead"),
    ("Engineering", "QA Engineer", "Engineering Manager"),
    ("Engineering", "Intern", "Tech Lead"),
    ("Human Resources", "HR Manager", "General Manager"),
    ("Human Resources", "HR Executive", "HR Manager"),
    ("Sales", "Sales Manager", "General Manager"),
    ("Sales", "Sales Executive", "Sales Manager"),
    ("Marketing", "Marketing Manager", "General Manager"),
    ("Marketing", "Graphic Designer", "Marketing Manager"),
    ("Marketing", "Content Writer", "Marketing Manager"),
    ("Finance", "Finance Manager", "General Manager"),
    ("Finance", "Accountant", "Finance Manager"),
    ("Operations", "Operations Manager", "General Manager"),
    ("Operations", "Office Coordinator", "Operations Manager"),
]

# username, full name, department, position, designation, shift, hire date, salary, manager username, status
#   department = None  -> org-wide executive (no department, no designation)
EMPLOYEES = [
    ("tariq.mehmood",   "Tariq Mehmood",   None, "Chairman",         None, None,      date(2015, 1, 5),  950000, None,             "active"),
    ("ayesha.siddiqui", "Ayesha Siddiqui", None, "CEO",              None, None,      date(2016, 3, 14), 780000, "tariq.mehmood", "active"),
    ("usman.farooq",    "Usman Farooq",    None, "General Manager",  None, "General", date(2017, 6, 1),  520000, "ayesha.siddiqui", "active"),

    ("hamza.ali",    "Hamza Ali",    "Engineering", "Engineering Manager", "Engineering Manager",     "General", date(2018, 2, 12), 340000, "usman.farooq", "active"),
    ("sara.qureshi", "Sara Qureshi", "Engineering", "Tech Lead",           "Tech Lead",               "General", date(2019, 8, 5),  280000, "hamza.ali",    "active"),
    ("bilal.ahmed",  "Bilal Ahmed",  "Engineering", "Software Engineer",   "Senior Software Engineer","General", date(2020, 1, 20), 210000, "sara.qureshi", "active"),
    ("sana.malik",   "Sana Malik",   "Engineering", "Software Engineer",   "Software Engineer",       "Morning", date(2022, 9, 1),  150000, "sara.qureshi", "active"),
    ("zain.abbas",   "Zain Abbas",   "Engineering", "Software Engineer",   "Software Engineer",       "Evening", date(2023, 4, 10), 140000, "sara.qureshi", "active"),
    ("hira.noor",    "Hira Noor",    "Engineering", "QA Engineer",         "QA Engineer",             "General", date(2022, 5, 16), 130000, "hamza.ali",    "active"),
    ("ali.hassan",   "Ali Hassan",   "Engineering", "Intern",              "Intern Developer",        "Morning", date(2026, 6, 15), 40000,  "sara.qureshi", "active"),
    ("hassan.raza",  "Hassan Raza",  "Engineering", "Software Engineer",   "Software Engineer",       "General", date(2021, 7, 19), 135000, "sara.qureshi", "resigned"),

    ("maryam.aslam", "Maryam Aslam", "Human Resources", "HR Manager",   "HR Manager",   "General", date(2018, 10, 8), 260000, "usman.farooq", "active"),
    ("kinza.rauf",   "Kinza Rauf",   "Human Resources", "HR Executive", "HR Executive", "General", date(2023, 1, 9),  95000,  "maryam.aslam", "active"),

    ("faisal.raza",  "Faisal Raza",  "Sales", "Sales Manager",   "Sales Manager",          "General", date(2018, 4, 23), 300000, "usman.farooq", "active"),
    ("daniyal.shah", "Daniyal Shah", "Sales", "Sales Executive", "Senior Sales Executive", "Morning", date(2020, 11, 2), 130000, "faisal.raza",  "active"),
    ("rabia.khan",   "Rabia Khan",   "Sales", "Sales Executive", "Sales Executive",        "Evening", date(2024, 2, 5),  90000,  "faisal.raza",  "active"),

    ("noman.iqbal",  "Noman Iqbal",  "Marketing", "Marketing Manager", "Marketing Manager", "General", date(2019, 3, 18), 270000, "usman.farooq", "active"),
    ("laiba.tariq",  "Laiba Tariq",  "Marketing", "Graphic Designer",  "Graphic Designer",  "General", date(2022, 12, 1), 110000, "noman.iqbal",  "active"),
    ("areeba.javed", "Areeba Javed", "Marketing", "Content Writer",    "Content Writer",    "Morning", date(2024, 8, 12), 85000,  "noman.iqbal",  "active"),

    ("saad.hussain", "Saad Hussain", "Finance", "Finance Manager", "Finance Manager",    "General", date(2017, 9, 11), 310000, "usman.farooq", "active"),
    ("mehwish.ali",  "Mehwish Ali",  "Finance", "Accountant",      "Senior Accountant",  "General", date(2021, 3, 29), 125000, "saad.hussain", "active"),

    ("imran.yousaf", "Imran Yousaf", "Operations", "Operations Manager", "Operations Manager", "General", date(2018, 7, 2),  250000, "usman.farooq",  "active"),
    ("zara.pervaiz", "Zara Pervaiz", "Operations", "Office Coordinator", "Office Coordinator", "Morning", date(2023, 10, 16), 80000,  "imran.yousaf", "active"),
]

# username, type, start offset (days from today), length (days), status, reason
LEAVES = [
    ("bilal.ahmed",  "annual", -20, 3, "approved", "Family trip to Murree"),
    ("sana.malik",   "sick",   -9,  2, "approved", "Fever and flu"),
    ("rabia.khan",   "casual", -5,  1, "approved", "Personal work"),
    ("hira.noor",    "annual", 7,   5, "pending",  "Sister's wedding"),
    ("zain.abbas",   "sick",   2,   2, "pending",  "Dental procedure"),
    ("laiba.tariq",  "casual", 4,   1, "pending",  "Passport office visit"),
    ("kinza.rauf",   "annual", -30, 4, "rejected", "Vacation (payroll week)"),
    ("daniyal.shah", "casual", -14, 1, "rejected", "Short notice"),
    ("mehwish.ali",  "sick",   -3,  2, "approved", "Migraine"),
    ("areeba.javed", "annual", 14,  7, "pending",  "Umrah trip"),
]


# ----------------------------------------------------------------------------------------------
# ORGANIZATIONS 2-5 (generated)
# ----------------------------------------------------------------------------------------------
# departments: {department: [(job title, level), ...]}   (the manager title is added automatically)
BLUEPRINTS = [
    dict(name="Nexa Software Solutions", code="nx", ceo="Farhan Qadir", industry="Software and IT services",
         departments={
             "Engineering":     [("Senior Software Engineer", "senior"), ("Software Engineer", "junior"), ("QA Engineer", "junior")],
             "Product Design":  [("Product Owner", "lead"), ("UI/UX Designer", "junior")],
             "DevOps":          [("DevOps Engineer", "senior"), ("Cloud Engineer", "junior")],
             "Sales":           [("Account Manager", "senior"), ("Sales Executive", "junior")],
             "Human Resources": [("Recruiter", "junior"), ("HR Executive", "junior")]}),
    dict(name="Green Valley Hospital", code="gv", ceo="Dr. Samina Bukhari", industry="Healthcare",
         departments={
             "Medical Services": [("Consultant Physician", "senior"), ("Medical Officer", "junior"), ("Staff Nurse", "junior")],
             "Pharmacy":         [("Senior Pharmacist", "senior"), ("Pharmacy Assistant", "junior")],
             "Laboratory":       [("Lab Technologist", "senior"), ("Lab Assistant", "junior")],
             "Administration":   [("Front Desk Officer", "junior"), ("Billing Officer", "junior")],
             "Housekeeping":     [("Housekeeping Supervisor", "lead"), ("Cleaner", "junior")]}),
    dict(name="Crescent Textile Mills", code="ct", ceo="Mian Rashid Latif", industry="Textile manufacturing",
         departments={
             "Production":      [("Production Supervisor", "lead"), ("Machine Operator", "junior"), ("Line Worker", "junior")],
             "Quality Control": [("Quality Inspector", "senior"), ("Lab Technician", "junior")],
             "Procurement":     [("Purchase Officer", "senior"), ("Store Keeper", "junior")],
             "Maintenance":     [("Maintenance Engineer", "senior"), ("Electrician", "junior")],
             "Finance":         [("Senior Accountant", "senior"), ("Accounts Clerk", "junior")]}),
    dict(name="Alpha Education Network", code="ae", ceo="Prof. Nadia Hameed", industry="Education",
         departments={
             "Academics":        [("Senior Lecturer", "senior"), ("Lecturer", "junior"), ("Teaching Assistant", "junior")],
             "Student Affairs":  [("Counsellor", "senior"), ("Admissions Officer", "junior")],
             "IT Support":       [("Systems Administrator", "senior"), ("Support Technician", "junior")],
             "Administration":   [("Office Manager", "lead"), ("Receptionist", "junior")],
             "Finance":          [("Fee Accountant", "senior"), ("Accounts Assistant", "junior")]}),
]

FIRST_NAMES = ["Ali", "Ahmed", "Hamza", "Usman", "Bilal", "Zain", "Hassan", "Faisal", "Omar", "Saad", "Imran", "Daniyal",
               "Talha", "Haris", "Kashif", "Adeel", "Waqas", "Shahid", "Junaid", "Rizwan", "Ayesha", "Fatima", "Sana",
               "Hira", "Maryam", "Zainab", "Amna", "Noor", "Iqra", "Laiba", "Sadia", "Rabia", "Mahnoor", "Hina",
               "Kinza", "Areeba", "Bushra", "Saima", "Aqsa", "Mehwish"]
LAST_NAMES = ["Khan", "Ahmed", "Malik", "Hussain", "Raza", "Sheikh", "Qureshi", "Butt", "Chaudhry", "Siddiqui", "Mirza",
              "Abbasi", "Javed", "Iqbal", "Naqvi", "Rana", "Bhatti", "Gill", "Awan", "Shah", "Farooq", "Yousaf", "Tariq", "Aslam"]
LEAVE_REASONS = ["Family function", "Fever and flu", "Personal work", "Medical check-up", "Travel", "Wedding in the family",
                 "Home repair", "Visa appointment"]
SALARY = {"manager": (250000, 400000), "lead": (200000, 280000), "senior": (150000, 230000), "junior": (70000, 140000)}


def make_org_spec(bp: dict, rng: random.Random) -> dict:
    """Turn one BLUEPRINT into the same data structures that organization 1 uses (17-22 employees)."""
    code, org = bp["code"], bp["name"]
    used_names = {bp["ceo"]}

    def new_name() -> str:
        while True:
            n = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
            if n not in used_names:
                used_names.add(n)
                return n

    def username(full: str) -> str:
        first, last = full.lower().split(" ", 1)
        return f"{first}.{last.replace(' ', '').replace('.', '')}.{code}"

    def hired() -> date:
        return date(2016, 1, 1) + timedelta(days=rng.randint(0, 3400))

    def pay(level: str) -> int:
        lo, hi = SALARY[level]
        return rng.randrange(lo, hi, 5000)

    departments = {d: f"{d} department of {org}" for d in bp["departments"]}
    designations, dept_positions, employees = [], [], []
    ceo_user, gm_name = f"ceo.{code}", new_name()
    gm_user = username(gm_name)
    employees.append((ceo_user, bp["ceo"], None, "CEO", None, None, date(2014, 1, 6), 900000, None, "active"))
    employees.append((gm_user, gm_name, None, "General Manager", None, "General", date(2016, 5, 2), 500000, ceo_user, "active"))

    staff_users = []
    for dept, titles in bp["departments"].items():
        mgr_title = f"{dept} Manager"
        designations.append((dept, mgr_title, "manager"))
        dept_positions.append((dept, mgr_title, "General Manager"))
        mgr_name = new_name()
        mgr_user = username(mgr_name)
        employees.append((mgr_user, mgr_name, dept, mgr_title, mgr_title, "General", hired(), pay("manager"), gm_user, "active"))
        for title, level in titles:
            designations.append((dept, title, level))
            dept_positions.append((dept, title, mgr_title))
        for k in range(rng.randint(2, 3)):                     # 2-3 staff per department
            title, level = titles[k % len(titles)]
            name = new_name()
            u = username(name)
            staff_users.append(u)
            employees.append((u, name, dept, title, title, rng.choice(list(SHIFTS)), hired(), pay(level), mgr_user, "active"))

    resigned = rng.choice(staff_users)                          # one resigned employee per organization
    employees = [e[:-1] + ("resigned",) if e[0] == resigned else e for e in employees]

    leaves = []
    for i, u in enumerate(rng.sample([u for u in staff_users if u != resigned], 8)):
        status, offset = [("approved", -rng.randint(5, 25)), ("approved", -rng.randint(2, 10)), ("approved", -rng.randint(15, 30)),
                          ("pending", rng.randint(3, 12)), ("pending", rng.randint(2, 9)), ("pending", rng.randint(5, 14)),
                          ("rejected", -rng.randint(8, 20)), ("rejected", -rng.randint(20, 35))][i]
        leaves.append((u, rng.choice(["annual", "sick", "casual"]), offset, rng.randint(1, 4), status, rng.choice(LEAVE_REASONS)))

    return dict(departments=departments, shifts=SHIFTS, designations=designations,
                org_positions=[("CEO", 1, None), ("General Manager", 2, "CEO")], dept_positions=dept_positions,
                employees=employees, leaves=leaves, admin_username=ceo_user)


# Organization 1 uses the hand-written data above; organizations 2-5 are generated from BLUEPRINTS by make_org_spec().
ORG1_SPEC = dict(departments=DEPARTMENTS, shifts=SHIFTS, designations=DESIGNATIONS, org_positions=ORG_POSITIONS,
                 dept_positions=DEPT_POSITIONS, employees=EMPLOYEES, leaves=LEAVES,
                 admin_username="ayesha.siddiqui")

ADMIN_LOGINS = {"ayesha.siddiqui": DEMO_ORG_NAME, "ceo.nx": "Nexa Software Solutions",
                "ceo.gv": "Green Valley Hospital", "ceo.ct": "Crescent Textile Mills", "ceo.ae": "Alpha Education Network"}
SUPERADMIN_USERNAME, SUPERADMIN_PASSWORD = "superadmin", "superadmin123"
ADMIN_PASSWORD = "admin123"


# ----------------------------------------------------------------------------------------------
# HELPERS
# ----------------------------------------------------------------------------------------------
def _to_utc_naive(local_date: date, local_time: time, plus_minutes: int = 0) -> datetime:
    """Local (Asia/Karachi) wall-clock -> naive UTC, which is how attendance times are stored."""
    local = datetime.combine(local_date, local_time, tzinfo=LOCAL_TZ) + timedelta(minutes=plus_minutes)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def _wipe(db: Session, org_id: int) -> None:
    """Delete seeded organization data while preserving the organization itself."""
    # Children first so no foreign key is violated.
    db.execute(delete(m.LeaveRequest).where(m.LeaveRequest.organization_id == org_id))
    db.execute(delete(m.Attendance).where(m.Attendance.organization_id == org_id))
    db.execute(m.Employee.__table__.update().where(m.Employee.organization_id == org_id).values(manager_id=None))
    db.execute(delete(m.Employee).where(m.Employee.organization_id == org_id))
    db.execute(m.Position.__table__.update().where(m.Position.organization_id == org_id).values(reports_to_id=None))
    db.execute(delete(m.Position).where(m.Position.organization_id == org_id))
    db.execute(delete(m.Designation).where(m.Designation.organization_id == org_id))
    db.execute(delete(m.Shift).where(m.Shift.organization_id == org_id))
    db.execute(delete(m.Department).where(m.Department.organization_id == org_id))
    ids = select(m.User.id).where(m.User.organization_id == org_id)
    db.execute(delete(m.AuditLog).where(m.AuditLog.organization_id == org_id))
    db.execute(delete(m.AgentLog).where(m.AgentLog.user_id.in_(ids)))
    db.execute(delete(m.User).where(m.User.organization_id == org_id))
    db.commit()


def _wipe_all(db: Session, org1: m.Organization) -> None:
    """--reset: clear seeded organization data while keeping the superadmin."""
    orgs = db.scalars(select(m.Organization)).all()
    for org in orgs:
        _wipe(db, org.id)
    extra = [o.id for o in orgs if o.id != org1.id]
    if extra:
        db.execute(delete(m.AgentLog).where(m.AgentLog.user_id.in_(select(m.User.id).where(m.User.organization_id.in_(extra)))))
        db.execute(delete(m.User).where(m.User.organization_id.in_(extra)))
        db.execute(delete(m.Organization).where(m.Organization.id.in_(extra)))
    db.commit()
    _restart_ids(db)


def _restart_ids(db: Session) -> None:
    """PostgreSQL only: next id = highest existing id + 1 (so emptied tables start at 1 again
    instead of continuing from the old numbers: 14, 15, ...)."""
    if db.bind.dialect.name != "postgresql":
        return
    for model in (m.LeaveRequest, m.Attendance, m.Employee, m.Position, m.Designation, m.Shift,
                  m.Department, m.User, m.Organization, m.AgentLog):
        table = model.__tablename__
        db.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)"))
    db.commit()


def _find_org(db: Session):
    return db.scalar(select(m.Organization).where(m.Organization.name == DEMO_ORG_NAME))


def _has_employees(db: Session, org_id: int) -> bool:
    return bool(db.scalar(select(func.count(m.Employee.id)).where(m.Employee.organization_id == org_id)))


# ----------------------------------------------------------------------------------------------
# BUILD ONE ORGANIZATION
# ----------------------------------------------------------------------------------------------
# Insert one complete organization in dependency order: departments & shifts -> designations -> positions -> users & employees
# -> managers (second pass) -> leave requests -> ~6 weeks of attendance.
def _build_org(db: Session, org_id: int, spec: dict, hashes: dict, rng: random.Random, ids) -> int:
    """Insert one complete organization (everything except the organization row itself). Returns #employees."""
    today = datetime.now(LOCAL_TZ).date()
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    depts = {}
    for name, desc in spec["departments"].items():
        depts[name] = m.Department(organization_id=org_id, name=name, description=desc)
        db.add(depts[name])
    shifts = {}
    for name, (start, end) in spec["shifts"].items():
        shifts[name] = m.Shift(organization_id=org_id, name=name, start_time=start, end_time=end)
        db.add(shifts[name])
    db.flush()

    designations = {}
    for dept, title, level in spec["designations"]:
        designations[(dept, title)] = m.Designation(organization_id=org_id, title=title, department_id=depts[dept].id, level=level)
        db.add(designations[(dept, title)])
    db.flush()

    org_pos = {}
    for title, rank, parent in spec["org_positions"]:
        org_pos[title] = m.Position(organization_id=org_id, title=title, rank=rank, department_id=None,
                                    reports_to_id=org_pos[parent].id if parent else None,
                                    description=f"Org-wide executive position: {title}")
        db.add(org_pos[title])
        db.flush()
    dept_pos = {}
    for dept, title, parent in spec["dept_positions"]:
        parent_obj = dept_pos.get((dept, parent)) or org_pos[parent]
        dept_pos[(dept, title)] = m.Position(organization_id=org_id, title=title, department_id=depts[dept].id,
                                             reports_to_id=parent_obj.id, rank=parent_obj.rank + 1,
                                             description=f"{title} - {dept}")
        db.add(dept_pos[(dept, title)])
        db.flush()

    emps = {}
    for username, full, dept, pos_title, des_title, shift, hired, salary, _mgr, status in spec["employees"]:
        n = next(ids)
        is_admin = username == spec["admin_username"]
        user = m.User(organization_id=org_id, username=username, email=f"{username}@example.com",
                      hashed_password=hashes["admin"] if is_admin else hashes["employee"],
                      role="admin" if is_admin else "employee", is_active=(status == "active"))
        db.add(user)
        db.flush()
        position = dept_pos[(dept, pos_title)] if dept else org_pos[pos_title]
        emp = m.Employee(
            organization_id=org_id, user_id=user.id, full_name=full, email=f"{username}@example.com",
            phone=f"0300-{1000000 + n * 111111}"[:13], national_id=f"37405-{1234500 + n * 7919:07d}-{n % 10}",
            department_id=depts[dept].id if dept else None, position_id=position.id,
            designation_id=designations[(dept, des_title)].id if des_title else None,
            shift_id=shifts[shift].id if shift else None, hire_date=hired, salary=salary, status=status)
        db.add(emp)
        emps[username] = emp
    db.flush()
    for username, *rest in spec["employees"]:        # second pass: managers (needs every id to exist)
        if rest[-2]:
            emps[username].manager_id = emps[rest[-2]].id
    db.flush()
    admin_user = db.scalar(select(m.User).where(
        m.User.organization_id == org_id, m.User.role == "admin"
    ).order_by(m.User.id))

    leave_days = {}
    for username, ltype, offset, length, status, reason in spec["leaves"]:
        start = today + timedelta(days=offset)
        end = start + timedelta(days=length - 1)
        db.add(m.LeaveRequest(organization_id=org_id, employee_id=emps[username].id, leave_type=ltype,
                              start_date=start, end_date=end, reason=reason, status=status,
                              approved_by=admin_user.id if status in ("approved", "rejected") and admin_user else None))
        if status == "approved":
            leave_days.setdefault(emps[username].id, set()).update(start + timedelta(days=d) for d in range(length))

    shift_by_id = {s.id: s for s in shifts.values()}
    for username, emp in emps.items():
        if emp.status != "active" or emp.shift_id is None:
            continue
        shift = shift_by_id[emp.shift_id]
        for back in range(42, -1, -1):
            day = today - timedelta(days=back)
            if day.weekday() >= 5 or day < emp.hire_date:           # skip Sat/Sun and pre-hire days
                continue
            if day in leave_days.get(emp.id, set()):
                db.add(m.Attendance(organization_id=org_id, employee_id=emp.id, date=day, status="leave"))
                continue
            roll = rng.random()
            if day == today:                                        # today: some in, some not yet
                if roll > 0.75:
                    continue
                check_in = _to_utc_naive(day, shift.start_time, rng.randint(-10, 10))
                if check_in > now_utc:
                    continue                                        # shift hasn't started yet
                db.add(m.Attendance(organization_id=org_id, employee_id=emp.id, date=day, check_in=check_in, status="present"))
                continue
            if roll < 0.05:                                         # absent
                db.add(m.Attendance(organization_id=org_id, employee_id=emp.id, date=day, status="absent"))
                continue
            late = roll < 0.17
            offset = rng.randint(LATE_GRACE_MINUTES + 1, LATE_GRACE_MINUTES + 75) if late else rng.randint(-15, LATE_GRACE_MINUTES - 1)
            db.add(m.Attendance(
                organization_id=org_id, employee_id=emp.id, date=day,
                check_in=_to_utc_naive(day, shift.start_time, offset),
                check_out=_to_utc_naive(day, shift.end_time, rng.randint(-20, 45)),
                status="late" if late else "present"))
    db.flush()
    return len(emps)


# ----------------------------------------------------------------------------------------------
# MAIN SEED
# ----------------------------------------------------------------------------------------------
def seed_demo_data(db: Session, reset: bool = False) -> bool:
    """Add local demo data; application startup never invokes this function."""
    org1 = _find_org(db)
    if not org1:
        org1 = m.Organization(name=DEMO_ORG_NAME, is_active=True)
        db.add(org1)
        db.flush()
    if reset:
        _wipe_all(db, org1)

    hashes = {"employee": hash_password(DEMO_PASSWORD), "admin": hash_password(ADMIN_PASSWORD)}
    ids = count(1)                                          # unique phone / national id numbers
    inserted = False

    # The superadmin belongs to no organization.
    if not db.scalar(select(m.User).where(m.User.username == SUPERADMIN_USERNAME)):
        db.add(m.User(organization_id=None, username=SUPERADMIN_USERNAME, email="superadmin@example.com",
                      hashed_password=hash_password(SUPERADMIN_PASSWORD), role="superadmin"))
        db.flush()
        inserted = True

    # Organization 1 -- hand-written demo data.
    if not _has_employees(db, org1.id):
        _build_org(db, org1.id, ORG1_SPEC, hashes, random.Random(42), ids)
        inserted = True
    else:                                                   # database seeded by an older version: make the CEO an admin
        ceo = db.scalar(select(m.User).where(m.User.username == ORG1_SPEC["admin_username"], m.User.organization_id == org1.id))
        if ceo and ceo.role == "employee":
            ceo.role = "admin"
            inserted = True

    # organizations 2-5 -- generated
    for bp in BLUEPRINTS:
        org = db.scalar(select(m.Organization).where(m.Organization.name == bp["name"]))
        if org and _has_employees(db, org.id):
            continue
        if not org:
            org = m.Organization(name=bp["name"])
            db.add(org)
            db.flush()
        spec = make_org_spec(bp, random.Random(f"oms-{bp['code']}"))      # same data on every run
        _build_org(db, org.id, spec, hashes, random.Random(f"oms-att-{bp['code']}"), ids)
        inserted = True

    db.commit()
    return inserted


# Command line:  python -m app.seed   (add --reset to wipe and re-seed). LOCAL/TEST DATABASES ONLY.
if __name__ == "__main__":
    from app.core.database import Base, SessionLocal, engine

    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        print("Demo data inserted." if seed_demo_data(session, reset="--reset" in sys.argv)
              else "Nothing to add - every organization already has employees (use --reset to re-seed).")
