"""Library branches: the superadmin lists branches and creates a new one together with its first librarian."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from lms.core.audit import audit
from lms.core.deps import Ctx, require_superadmin
from lms.core.errors import NotFound, commit_or_conflict, flush_or_conflict
from lms.core.security import generate_temp_password, hash_password
from lms.db import get_db
from lms.models import Library, User
from lms.schemas.people import LibraryCreate, LibraryOut

router = APIRouter(prefix="/api/libraries", tags=["libraries"])


# GET /api/libraries - superadmin - lists every branch.
@router.get("", response_model=list[LibraryOut])
def list_libraries(ctx: Ctx = Depends(require_superadmin), db: Session = Depends(get_db)) -> list[Library]:
    """All branches ordered by name."""
    return list(db.scalars(select(Library).order_by(Library.name)))


# GET /api/libraries/{id} - superadmin - one branch.
@router.get("/{library_id}", response_model=LibraryOut)
def get_library(library_id: int, ctx: Ctx = Depends(require_superadmin), db: Session = Depends(get_db)) -> Library:
    """One branch or 404."""
    lib = db.get(Library, library_id)
    if lib is None:
        raise NotFound("Library")
    return lib


# POST /api/libraries - superadmin - creates a branch and its first librarian (temporary password shown once).
@router.post("", status_code=201)
def create_library(body: LibraryCreate, ctx: Ctx = Depends(require_superadmin), db: Session = Depends(get_db)) -> dict:
    """Create the branch and a librarian who must change the temporary password at first login."""
    lib = Library(name=body.name.strip(), code=body.code.upper(), address=body.address)
    db.add(lib)
    flush_or_conflict(db, "A library with this name or code already exists")
    temp = generate_temp_password()
    librarian = User(library_id=lib.id, email=body.librarian_email.strip().lower(), password_hash=hash_password(temp),
                     full_name=body.librarian_name.strip(), role="librarian", must_change_password=True)
    db.add(librarian)
    flush_or_conflict(db, "A user with this e-mail already exists")
    audit(db, library_id=lib.id, user_id=ctx.user_id, action="library.create", entity="library", entity_id=lib.id,
          detail={"librarian": librarian.email})
    commit_or_conflict(db, "A library with this name or code, or a user with this e-mail, already exists")
    return {"library": LibraryOut.model_validate(lib), "librarian_email": librarian.email, "temp_password": temp}
