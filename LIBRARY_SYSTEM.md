# Library Management System

The application UI is a React + Vite TypeScript client served at `/app/` by
FastAPI. The library API is under `/api/`; PostgreSQL is used by default and
the same SQLAlchemy models run on SQLite in tests. Existing OMS tables and
routes remain available for compatibility; the LMS stores its data in
`lms_*` tables and applies additive migrations only.

## Run locally

Use the existing project environment and configure `DATABASE_URL`,
`SECRET_KEY` (or `JWT_SECRET`), and an initial administrator account. Run the
API and client with:

```powershell
python -m pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
Set-Location .\frontend
npm ci
npm run dev
```

The Vite server proxies `/api/*` to FastAPI. Production builds are served at
`/app/`. The React app does not seed a database or replace existing records.
Set `SUPERADMIN_EMAIL` and `SUPERADMIN_PASSWORD` for first startup to create
the initial LMS superadmin. Remove the bootstrap password after the account
has been created. The superadmin can then create the first library and its
librarian through the LMS API.

## Authentication and data scope

LMS JWTs resolve to a database-backed `(user_id, role, library_id)` context.
Roles are `superadmin`, `librarian`, and `student`. Librarians and students
are pinned to one library; students see their own circulation records;
superadmins can read across libraries but cannot mutate branch records.
Passwords, role checks, and tenant filters are enforced by FastAPI.

## Circulation and assistant

Issue, return, renew, reservation promotion, and fine calculation use the
transactional service layer. AI SQL access is a registry of fixed, read-only,
scoped ORM queries with a hard row cap; there is no model-provided SQL
execution. Library writes requested through the assistant are staged and
require an authenticated, one-time confirmation request. The answer's
grounding score is computed on the server from the tool evidence.

`LLM_PROVIDER` accepts `anthropic`, `gemini`, `ollama`, `fake`, or `auto`.
`auto` chooses Anthropic/Gemini when configured and otherwise uses local
Ollama. `EMBEDDING_PROVIDER` accepts `local`, `gemini`, or `fake`.
Knowledge documents are chunked and indexed in the local persistent
`CHROMA_PATH` directory (default `./data/chroma`); the vector-store adapter
uses a local SQLite fallback if Chroma is unavailable. Use the protected
`POST /api/knowledge/index` endpoint to index the caller's library.

## Tests

```powershell
python -m pytest tests -q
Set-Location .\frontend
npm test
npm run build
```
