"""Health endpoint for load balancers and the deployment scripts."""
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from lms.db import get_db

router = APIRouter(prefix="/api", tags=["health"])


# GET /api/health - anyone - reports that the API and the database answer.
@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    """Return ok when a trivial database query succeeds."""
    db.execute(text("SELECT 1"))
    return {"status": "ok"}
