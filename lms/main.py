"""FastAPI application: routers, error handling, startup migrations and (in production) the built frontend at /app/."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import db as database
from lms.config import settings
from lms.core.errors import RuleError
from lms.migrations import run_migrations
from lms.routers import (auth, authors, books, categories, copies, fines, health, libraries, loans, members,
                         reservations, users)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Apply pending migrations once at startup."""
    run_migrations(database.engine)
    yield


app = FastAPI(title="Library Management System", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"], allow_credentials=True)


@app.exception_handler(RuleError)
async def rule_error_handler(_request: Request, exc: RuleError) -> JSONResponse:
    """Business-rule violations become {"detail": message} with the right status code."""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


# One router per feature (see each file for the endpoint list).
for module in (health, auth, libraries, users, members, categories, authors, books, copies, loans, reservations, fines):
    app.include_router(module.router)

# Production: serve the built React app under /app/ (the dev server proxies the API instead).
_dist = Path(settings.frontend_dist)
if _dist.exists():
    app.mount("/app", StaticFiles(directory=_dist, html=True), name="frontend")

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        """Send visitors of / to the app."""
        return RedirectResponse("/app/")
