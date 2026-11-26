"""
PostgreSQL data modelling.

MULTI-TENANCY: every table (except `organizations` itself) has an
`organization_id` FK. All queries in the routers filter by the logged-in
user's organization_id, so one organization can never see another's data.

ENTITIES
organizations    <- the company/tenant that owns everything below
users            <- login accounts. role: superadmin (organization_id = NULL, sees all organizations) /
                    admin (the administrator of ONE organization) / employee
agent_logs       <- audit trail of every AI-agent tool call (who asked, which tool, which arguments)
departments      <- e.g. Engineering, HR, Sales
positions        <- the org-chart boxes. Either ORG-WIDE (Chairman, CEO, General Manager: no department)
                    or DEPARTMENT-SPECIFIC (IT Manager, Software Engineer ...). Each position can
                    "report to" another position, which is what builds the hierarchy tree.
designations     <- job titles + seniority level, belong to a department
shifts           <- work shift timings
employees        <- one profile per user; has a position (and the position's department)
attendance       <- one row per employee per day
leave_requests   <- leave applications, approved/rejected by an organization admin
"""
from datetime import date, datetime, time, timezone
from typing import Optional

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Float, Index, Integer, Numeric, String, Text, Time, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _org_fk() -> Mapped[int]:
    """Same column on every tenant table: FK -> organizations.id, indexed (filtered on every request)."""
    return mapped_column(ForeignKey("organizations.id"), index=True)


# Tenant (company). Every other business table points back to one organization.
class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class User(Base):
    """Login accounts. Roles are 'superadmin', 'admin' and 'employee'.
    Email is the login identifier; username remains for legacy integrations.
    organization_id is NULL only for the superadmin (who belongs to no single organization)."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[Optional[int]] = mapped_column(ForeignKey("organizations.id"), index=True, nullable=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(150), unique=True, index=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="employee")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# A department of one organization (Engineering, Sales ...).
class Department(Base):
    __tablename__ = "departments"
    # Department names are unique PER ORGANIZATION (two orgs may both have "Sales").
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_org_department_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Position(Base):
    """One box on the organization chart.

    * department_id = NULL  -> ORG-WIDE position (Chairman, CEO, General Manager).
    * department_id = N     -> belongs to that department only (e.g. 'UI/UX Designer' in Web Design).
    * reports_to_id         -> the position directly above this one (builds the tree).
    * rank                  -> depth in the chart: 1 = top (Chairman), 2 = CEO, 3 = General Manager,
                               4 = Department Manager, 5 = team members ...
    """
    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=True, index=True)
    reports_to_id: Mapped[int] = mapped_column(ForeignKey("positions.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(100))
    rank: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# Job title + seniority level (intern/junior/senior/lead/manager) inside a department.
class Designation(Base):
    __tablename__ = "designations"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    title: Mapped[str] = mapped_column(String(100))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    level: Mapped[str] = mapped_column(String(20), default="junior")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# Working hours (start/end time). Used to decide whether a check-in is late.
class Shift(Base):
    __tablename__ = "shifts"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    name: Mapped[str] = mapped_column(String(50))
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)


# The HR profile of a person. Separate from User: a profile can exist before the person has a login.
class Employee(Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    # NULL until the employee has a login (admin adds the profile first, the employee registers later).
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), unique=True, nullable=True)
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str] = mapped_column(String(150), unique=True)
    phone: Mapped[str] = mapped_column(String(30), nullable=True)
    national_id: Mapped[str] = mapped_column(String(30), nullable=True)
    # department_id is NULL for org-wide executives (Chairman, CEO, General Manager).
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("positions.id"))          # org-wide, or from department_id
    designation_id: Mapped[int] = mapped_column(ForeignKey("designations.id"), nullable=True)
    shift_id: Mapped[int] = mapped_column(ForeignKey("shifts.id"), nullable=True)
    hire_date: Mapped[date] = mapped_column(Date)
    salary: Mapped[float] = mapped_column(Numeric(10, 2), nullable=True)
    # active / resigned / terminated
    status: Mapped[str] = mapped_column(String(20), default="active")
    # Soft delete: the row stays (attendance and audit history depend on it) but is hidden from normal lists.
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Self-reference: the employee's direct manager (another row of this same table).
    manager_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# One row per employee per day (check-in, check-out, status).
class Attendance(Base):
    __tablename__ = "attendance"
    # The database itself refuses a second attendance row for the same employee and day.
    __table_args__ = (UniqueConstraint("employee_id", "date", name="uq_employee_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    date: Mapped[date] = mapped_column(Date)
    check_in: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    check_out: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="present")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    @property
    def work_hours(self) -> float | None:
        """Hours between check-in and check-out (None until the employee checks out)."""
        if self.check_in and self.check_out:
            return round((self.check_out - self.check_in).total_seconds() / 3600, 2)
        return None


# A leave application. Starts as 'pending'; an organization admin approves or rejects it.
class LeaveRequest(Base):
    __tablename__ = "leave_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    leave_type: Mapped[str] = mapped_column(String(20))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    # User id of the admin who approved/rejected the request.
    approved_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=True)


# (AI assistant audit trail) every chat question and every tool the AI called is saved here.
class AgentLog(Base):
    """Audit trail: one row per AI-agent chat request (tool='chat') and per tool call."""
    __tablename__ = "agent_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    agent: Mapped[str] = mapped_column(String(10))                       # 'super' or 'org'
    organization_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # scope used (None = all orgs)
    tool: Mapped[str] = mapped_column(String(60))
    arguments: Mapped[str] = mapped_column(Text, nullable=True)         # JSON text
    row_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# (Change audit trail) who created/updated/deactivated organizations, admins, employees and locations.
class AuditLog(Base):
    """Immutable record of organization, admin-account and employee changes."""
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_name: Mapped[str] = mapped_column(String(150))
    actor_role: Mapped[str] = mapped_column(String(20))
    organization_id: Mapped[Optional[int]] = mapped_column(ForeignKey("organizations.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(30), index=True)
    entity_type: Mapped[str] = mapped_column(String(30), index=True)
    entity_id: Mapped[int] = mapped_column(Integer)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


# Used for brute-force protection: 5 failed logins in 15 minutes -> temporary block (see routers/auth.py).
class LoginAttempt(Base):
    """Failed login attempts keyed by a one-way hash of the normalized email."""
    __tablename__ = "login_attempts"
    __table_args__ = (Index("ix_login_attempt_hash_time", "identifier_hash", "attempted_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    identifier_hash: Mapped[str] = mapped_column(String(64))
    attempted_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ----------------------------------------------------------------------------
# Employee location tracking (see app/tracking/ and app/routers/tracking.py)
# ----------------------------------------------------------------------------
# BigInteger primary key for millions of rows; SQLite (tests) needs plain Integer to autoincrement.
_BigId = BigInteger().with_variant(Integer, "sqlite")


# A named place with an optional GPS centre + radius (geofence), used to turn GPS points into place names.
class Location(Base):
    """A named place inside an organization (office, meeting room, lab, cafeteria...)."""
    __tablename__ = "locations"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_location_org_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(30), default="room")            # office / room / lab / cafeteria / site
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # centre of the geofence
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    radius_m: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # geofence radius in metres
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# Privacy: an employee's location events are accepted only while consented=True.
class TrackingConsent(Base):
    """Has the employee agreed to location tracking? Events of employees without active consent are rejected."""
    __tablename__ = "tracking_consents"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), unique=True, index=True)
    consented: Mapped[bool] = mapped_column(Boolean, default=False)
    policy_version: Mapped[str] = mapped_column(String(20), default="v1")
    consented_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class LocationEvent(Base):
    """One location detection (GPS / Wi-Fi / beacon / QR). The big table: millions of rows."""
    __tablename__ = "location_events"
    __table_args__ = (
        UniqueConstraint("organization_id", "event_id", name="uq_event_org_eventid"),     # duplicate prevention
        Index("idx_employee_location_time", "organization_id", "employee_id", "timestamp"),  # latest-location queries
        Index("ix_location_events_location_time", "organization_id", "location_id", "timestamp"),
    )

    id: Mapped[int] = mapped_column(_BigId, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64))                         # unique id from the source system
    organization_id: Mapped[int] = _org_fk()
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    department_id: Mapped[Optional[int]] = mapped_column(ForeignKey("departments.id"), nullable=True)
    location_id: Mapped[Optional[int]] = mapped_column(ForeignKey("locations.id"), nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime)                     # when it was detected (UTC)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=_now)     # when our server got it (UTC)
    accuracy_m: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="gps")            # gps / wifi / beacon / qr / rfid
    event_status: Mapped[str] = mapped_column(String(20), default="valid")


class IngestionRun(Base):
    """One ingestion batch (CSV file or API batch): the checkpoint / watermark and audit of what was loaded."""
    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = _org_fk()
    source_name: Mapped[str] = mapped_column(String(200))                    # file name or "api"
    rows_read: Mapped[int] = mapped_column(Integer, default=0)
    rows_inserted: Mapped[int] = mapped_column(Integer, default=0)
    rows_duplicate: Mapped[int] = mapped_column(Integer, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0)
    watermark: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)   # newest event time loaded so far
    status: Mapped[str] = mapped_column(String(20), default="completed")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
