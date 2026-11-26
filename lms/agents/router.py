"""Library assistant and knowledge indexing API."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from lms.agents.engine import run_agent
from lms.agents.tools import confirm_pending_action
from lms.core.audit import audit
from lms.core.deps import Ctx, current_ctx, require_librarian, require_staff
from lms.core.errors import NotFound
from lms.db import get_db
from lms.models import Book, KnowledgeDocument
from lms.rag.index import index_knowledge_documents
from lms.rag.retriever import retrieve

router = APIRouter(prefix="/api", tags=["assistant and knowledge"])


class ChatIn(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    conversation_id: str | None = Field(default=None, max_length=64)
    provider: Literal["anthropic", "gemini", "ollama", "fake"] | None = None


class ConfirmIn(BaseModel):
    confirmation_token: str = Field(min_length=32, max_length=64)


class KnowledgeIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=50000)
    doc_type: Literal["summary", "table_of_contents", "author_bio", "review", "reading_guide",
                      "library_policy", "faq"] = "faq"
    language: str = Field(default="en", max_length=10)
    book_id: int | None = None


@router.post("/agent/chat")
def chat(body: ChatIn, ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    return run_agent(db, ctx, body.question.strip(), body.conversation_id, body.provider)


@router.post("/agent/actions/confirm")
def confirm_action(body: ConfirmIn, ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """The authenticated user explicitly confirms one pending, owner-bound write action."""
    return confirm_pending_action(db, ctx, body.confirmation_token)


@router.get("/knowledge/search")
def search_knowledge(query: str, limit: int = 5, ctx: Ctx = Depends(current_ctx)) -> dict:
    limit = min(max(limit, 1), 20)
    results = retrieve(query.strip(), library_id=ctx.library_id, top_k=limit)
    return {"items": [result.__dict__ for result in results]}


@router.post("/knowledge/documents", status_code=201)
def create_knowledge(body: KnowledgeIn, ctx: Ctx = Depends(require_librarian),
                     db: Session = Depends(get_db)) -> dict:
    if body.book_id is not None:
        book = db.scalar(select(Book).where(Book.id == body.book_id, Book.library_id == ctx.library_id,
                                            Book.is_deleted.is_(False)))
        if book is None:
            raise NotFound("Book")
    doc = KnowledgeDocument(
        library_id=ctx.library_id, book_id=body.book_id, doc_type=body.doc_type, title=body.title.strip(),
        language=body.language, content=body.content.strip(), content_hash="",
    )
    db.add(doc)
    db.flush()
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="knowledge.create",
          entity="knowledge_document", entity_id=doc.id, detail={"title": doc.title})
    db.commit()
    return {"id": doc.id, "title": doc.title, "doc_type": doc.doc_type, "book_id": doc.book_id}


@router.post("/knowledge/index")
def index_knowledge(library_id: int | None = None, ctx: Ctx = Depends(require_staff),
                    db: Session = Depends(get_db)) -> dict:
    """Index the caller's own branch; the superadmin must specify one branch."""
    selected = ctx.library_id if ctx.role != "superadmin" else library_id
    if selected is None:
        raise HTTPException(422, "Select a library to index")
    return index_knowledge_documents(db, library_id=selected, user_id=ctx.user_id)
