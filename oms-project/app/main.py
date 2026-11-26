"""Entry point. Run with:  uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from pathlib import Path

from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app import models
from app.core.config import (
    CORS_ORIGINS, SUPERADMIN_EMAIL, SUPERADMIN_NAME, SUPERADMIN_PASSWORD, SUPERADMIN_USERNAME,
)
from app.core.database import Base, SessionLocal, engine
from app.core.migrations import apply_migrations
from app.core.security import hash_password
from app.routers import (
    attendance, auth, departments, designations, employees,
    agent, audit, dashboard, leaves, org_chart, organizations, positions, shifts, users, superadmin_data,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """On startup: create tables and apply safe, additive schema/data migrations."""
    Base.metadata.create_all(bind=engine)
    apply_migrations(engine)
    with SessionLocal() as db:
        if SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD and not db.scalar(
            select(models.User.id).where(models.User.role == "superadmin")
        ):
            username_taken = db.scalar(select(models.User.id).where(models.User.username == SUPERADMIN_USERNAME))
            email_taken = db.scalar(select(models.User.id).where(models.User.email == SUPERADMIN_EMAIL.lower()))
            if username_taken or email_taken:
                raise RuntimeError("Superadmin bootstrap email or username is already in use.")
            db.add(models.User(
                organization_id=None,
                username=SUPERADMIN_USERNAME,
                email=SUPERADMIN_EMAIL.lower(),
                full_name=SUPERADMIN_NAME,
                hashed_password=hash_password(SUPERADMIN_PASSWORD),
                role="superadmin",
            ))
            db.commit()
    yield


app = FastAPI(title="Organization Management System", version="3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(IntegrityError)
async def integrity_error_handler(request: Request, exc: IntegrityError):
    """A database rule was broken (duplicate value, or deleting a row that other rows still use).
    Return a clean 409 instead of a 500 crash."""
    return JSONResponse(status_code=409, content={
        "detail": "This change conflicts with existing data (a duplicate value, or other records still depend on this one)."})

app.include_router(organizations.router)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(departments.router)
app.include_router(positions.router)
app.include_router(org_chart.router)
app.include_router(designations.router)
app.include_router(shifts.router)
app.include_router(employees.router)
app.include_router(attendance.router)
app.include_router(leaves.router)
app.include_router(agent.router)
app.include_router(dashboard.router)
app.include_router(superadmin_data.router)
app.include_router(audit.router)


def _frontend_directory() -> Path | None:
    """Use bundled static assets in Docker, or the local Vite build during development."""
    candidates = [
        Path(__file__).parent / "static",
        Path(__file__).resolve().parents[1] / "frontend" / "dist",
    ]
    return next((path for path in candidates if (path / "index.html").is_file()), None)


frontend_directory = _frontend_directory()
if frontend_directory:
    app.mount("/app", StaticFiles(directory=frontend_directory, html=True), name="frontend")


@app.get("/chat", include_in_schema=False)
def chat_page():
    """Keep the old chat URL working by redirecting it to the application."""
    return RedirectResponse(url="/app/", status_code=307)


@app.get("/health", tags=["Root"])
def health():
    return {"status": "ok"}


@app.get("/", tags=["Root"])
def root():
    return RedirectResponse(url="/app/", status_code=307)
