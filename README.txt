OMS — ORGANIZATION MANAGEMENT SYSTEM
====================================

This project contains a FastAPI + SQLAlchemy + PostgreSQL API and a React 18,
TypeScript and Vite frontend. FastAPI serves the production frontend at /app/.

ROLES
-----
• Superadmin: manages organizations and organization-admin accounts. Can view
  organization and employee data, but cannot change employee, attendance,
  leave, department, position, designation, or shift data.
• Admin: manages workforce and reference data inside the organization linked
  to the admin's account.
• Employee: views their own profile, attendance, shifts, and leave requests.

Employees can register only when an admin has already added their email to the
employee roster. The role and organization are assigned by the server.
Admin accounts are created only by a superadmin. New admin accounts receive a
temporary password and must change it at first sign-in.

DATABASE SAFETY AND HR ROLE MIGRATION
-------------------------------------
The application applies an additive, idempotent schema migration at startup.
It adds the required columns/tables, allows employee profiles without login
accounts, and converts existing role='hr' users to role='employee'. Existing
User records are retained; the migration does not invent employee profile
details or delete attendance, leave, or other organization data. An admin must
add each required employee profile. If an unlinked migrated employee account
has the same organization and email, adding that profile links it to the
existing login and preserves its password.

There is no automatic demo seeding on application startup. Do not run the
manual demo seed command against production data. Before deploying this
migration to an existing database, take and verify a database backup:

    pg_dump --format=custom --file=oms-before-rbac.dump "$DATABASE_URL"

Keep the backup outside the application container. Test restoration using a
separate non-production database before relying on the backup.

LOCAL DEVELOPMENT — WINDOWS POWERSHELL
--------------------------------------
Requirements: Python 3.12+, Node.js 22.12+, npm, and PostgreSQL 15+.

1. Create the local environment file if you do not already have one:

       if (!(Test-Path .env)) { Copy-Item .env.example .env }

2. Create a PostgreSQL database named ems_db and edit .env. Set DATABASE_URL
   and a random SECRET_KEY of at least 32 characters. To create the first
   superadmin, set SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD. The app creates
   it only when no superadmin exists. Remove the bootstrap password from the
   environment after the account is created. Keep .env private and uncommitted.

3. Install dependencies and start the API:

       python -m venv .venv
       .\.venv\Scripts\Activate.ps1
       python -m pip install -r requirements.txt
       uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

4. In another PowerShell window, start the frontend:

       Set-Location .\frontend
       npm ci
       npm run dev

Open http://localhost:5173. The API documentation is at
http://localhost:8000/docs and the health endpoint is http://localhost:8000/health.

DEMO DATA FOR LOCAL DEVELOPMENT ONLY
------------------------------------
The seed data is optional and is never loaded automatically. Use a disposable
local database only:

    python -m app.seed

The seed command's `--reset` option deletes seeded organization data. Never
run it against production or any database containing data you need.

TESTS AND BUILDS
----------------
From the project root:

    python -m pytest tests -q

From frontend:

    npm ci
    npm test
    npm run build

VERCEL DEPLOYMENT (TWO PROJECTS FROM ONE GITHUB REPOSITORY)
-----------------------------------------------------------
1. Backend project: root directory = repository root. Vercel runs index.py
   (FastAPI). Environment variables: DATABASE_URL, SECRET_KEY, CORS_ORIGINS
   (the frontend URL), LLM_PROVIDER plus one API key, and optionally
   SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD for the first superadmin.
2. Frontend project: root directory = frontend. Environment variable:
   VITE_API_BASE_URL = the backend URL (no trailing slash).
3. Verify GET /health on the backend, then sign in on the frontend.

AI ASSISTANT
------------
For local Ollama, set LLM_PROVIDER=ollama and install the configured model.
On Vercel, use a hosted provider (gemini or anthropic) and keep provider keys in
the Vercel environment variables. The assistant's data tools are read-only and derive each
organization's scope from the authenticated account.

EMPLOYEE LOCATION TRACKING
--------------------------
Consent-based location tracking, incremental ingestion, dwell-time analytics and AI tools. Tables are created
automatically on startup (locations, tracking_consents, location_events, ingestion_runs).

Synthetic demo data (no real employee data):   python -m app.seed_locations --days 7
Load real/instructor data (admin login):       POST /tracking/ingest/csv   (initial file, then one file per day)
CSV columns: event_id, timestamp, employee_id (or employee_email) [+ location_id or location_name, latitude, longitude,
accuracy_m, source]. Re-uploading a file is safe: existing event_ids are skipped.

Admin API:    /tracking/locations, /tracking/events, /tracking/ingest/csv, /tracking/ingestions, /tracking/current,
              /tracking/history, /tracking/dwell, /tracking/dwell/organization, /tracking/occupancy
Employee API: PUT /tracking/consent, GET /tracking/consent/me, POST /tracking/events/me
AI tools:     employee_current_location, employee_location_history, employee_dwell_time, who_is_in_location

Settings (.env): TRACKING_REQUIRE_CONSENT=true   events of employees without consent are rejected
                 TRACKING_MAX_GAP_MINUTES=30     no update for longer than this = tracking gap, not time at a location
                 (use a bigger value if your data has only one event per movement instead of periodic pings)
                 TRACKING_CURRENT_MINUTES=60     older than this = "last seen", not "currently here"
                 TRACKING_MAX_BATCH=5000         events per API call

AI CHARTS AND MAPS
------------------
The AI assistant (admins) can draw visuals. The model only chooses the tool and the chart type; every number comes from the database.
  "Show Ali's work hours for the last 14 days"      -> bars of hours worked per day next to the shift length, P/L/A/V per day (default)
  "... as a line graph / histogram / pie chart"     -> the chart type you name
  "Show Ali on the office map"                      -> office map with the employee highlighted
Tools: employee_work_summary, employee_dwell_time (bar or pie), headcount_by_department (bar), office_map.
REST: GET /work-summary?employee_id=&date_from=&date_to=&chart_type=bar|line|histogram|pie  (employees get their own summary)
Locations demo data (9 locations per organization):  python -m app.seed_locations --reset

NEW: IMPORT ATTENDANCE FROM EXCEL, CREATE ORGANIZATIONS BY CHAT, ACCURACY SCORE
-------------------------------------------------------------------------------
All three live in the SUPERADMIN assistant page (AI assistant).

1) Excel / CSV import (for the days the live system was down)
   - Click "Attach Excel / CSV" (use "Template" for the column layout; see also samples/attendance_import_template.csv).
   - Columns: organization, employee_email  (required)  +  shift, shift_start, shift_end, date, check_in, check_out, status (optional).
   - Type: "check my attached sheet and load the attendance". The assistant shows a PREVIEW (rows per organization, errors).
   - Then it asks you to confirm; only after you say yes (in a later message) the rows are saved to the database.
   - Existing attendance for the same employee and day is kept unless you ask to overwrite it.
   - Limits: .xlsx or .csv, 5 MB, 5000 rows per file. Times are local time (TIMEZONE in .env).
2) Create an organization by chat
   - Say "I want to create a new organization". The assistant checks if the name (or a similar one) exists, asks for the admin's
     name and email, shows a summary, and creates it after you confirm. A temporary password is generated and shown once.
3) Accuracy under every answer
   - A percentage + reasons. It is calculated by the server from the data the tools returned (not guessed by the AI).
     It is an estimate of how well the answer is backed by data, never a guarantee, and never 100%.
Note: normal REST endpoints still refuse superadmin writes to employee/attendance data; only this confirmed assistant path can write.
Uploaded files wait in the server's memory (fine for ONE ECS task).

PROJECT FILES
-------------
See PROJECT_GUIDE.md for a short explanation of what every file and folder is for.
