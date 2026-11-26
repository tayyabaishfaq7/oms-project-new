# OMS project guide: what each file is for

## Root
| File | Purpose |
|---|---|
| README.txt | How to run, test and deploy (local, Vercel). |
| .env.example | Template for your private `.env` (database, secret key, AI keys). Copy it to `.env`. |
| requirements.txt / requirements-dev.txt | Python packages for the app / for the app + tests. |
| pytest.ini | Test runner settings. |
| .gitignore | Files Git must skip (secrets, caches, node_modules). |
| index.py | Entry point for Vercel: exposes the FastAPI `app`. |
| samples/attendance_import_template.csv | Example layout of the attendance/shift sheet for the import. |
| scripts/create_readonly_user.sql | Optional: read-only PostgreSQL user for the AI agents. |

## Backend: app/
| File | Purpose |
|---|---|
| main.py | Starts the app: creates tables, runs migrations, bootstraps superadmin, registers routers, serves the frontend at /app/. |
| models.py | Database tables (SQLAlchemy). |
| schemas.py | Request/response shapes (Pydantic validation). |
| dependencies.py | Login check and role check used by every protected endpoint. |
| audit.py | Writes change-history rows (audit log). |
| account_helpers.py | Generates unique usernames. |
| imports.py | Reads and validates Excel/CSV attendance + shift sheets and saves them (superadmin import). |
| work_summary.py | Day-by-day work/attendance calculation for one employee. |
| seed.py | Demo data (5 organizations). Local/test only. |
| seed_locations.py | Demo location-tracking data. Local/test only. |
| core/config.py | Reads all settings from `.env`. |
| core/database.py | Database engine, sessions, read-only session for the AI. |
| core/security.py | Password hashing and JWT tokens. |
| core/migrations.py | Safe upgrades of older databases. |
| routers/ | One file per feature = the API endpoints: auth, users, organizations, employees, departments, designations, positions, org_chart, shifts, attendance, leaves, dashboard, superadmin_data (read-only superadmin view), audit, work_summary, agent (AI chat), tracking (locations). |
| agents/runner.py | Runs one AI chat turn (model, tools, loop, logging). |
| agents/tools.py | The only database functions the AI may call (read-only, organization-scoped). |
| agents/prompts.py | Instructions given to the AI. |
| agents/actions.py | The only WRITING agent tools (create organization, import file) with human-confirmation guard, plus in-memory uploads. |
| agents/accuracy.py | Calculates the accuracy % shown under each answer from the tool results. |
| agents/charts.py | Builds chart data from tool results. |
| agents/ollama_client.py, gemini_client.py | Adapters so local Ollama and Google Gemini work like the Claude client. |
| tracking/ingestion.py | Validates and loads location events (no duplicates, consent checked). |
| tracking/analytics.py | Current location, history, time per location, occupancy, map data. |

## Tests: tests/
conftest.py (shared setup, fake AI), test_agent_actions (import, create organization, accuracy), test_agents, test_auth_rbac, test_dashboard, test_gemini, test_ollama, test_migrations, test_superadmin_data, test_tracking, test_work_summary.

## Frontend: frontend/
| File | Purpose |
|---|---|
| package.json / package-lock.json | npm dependencies and scripts (JSON cannot hold comments): `dev`, `build`, `test`. Lock file pins exact versions. |
| vite.config.ts | Dev server, API proxy, build base path /app/. |
| tsconfig.json | TypeScript settings. |
| index.html | Page shell. |
| src/main.tsx | Starts React. |
| src/App.tsx | Login, layout and most pages (dashboard, management, attendance, leaves, departments, AI assistant, audit, account). |
| src/RolePages.tsx | Superadmin organizations/employee pages and admin employee page. |
| src/TrackingPage.tsx | Location tracking page, plus Chart and OfficeMap components. |
| src/api.ts | Single function for all backend calls. |
| src/permissions.ts | Which pages each role sees. |
| src/styles.css | All styling, incl. dark theme. |
| src/*.test.ts(x), env.d.ts | Frontend tests and Vite types. |
