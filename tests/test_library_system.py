"""Focused tests for library tenant scope and explicit assistant write confirmation."""
from datetime import timedelta
import uuid

import pytest
from sqlalchemy import select

from lms.agents.accuracy import score_answer
from lms.agents.tools import confirm_pending_action, execute_tool, tool_definitions
from lms.core.deps import Ctx
from lms.core.errors import NotFound
from lms.core.security import hash_password
from lms.core.time import local_today
from lms.models import Book, BookCopy, KnowledgeDocument, Library, Loan, Member, Reservation, User
from lms.rag.embeddings import FakeEmbeddings
from lms.rag.index import index_knowledge_documents
from lms.rag.retriever import retrieve
from lms.rag.store import get_store


def _library(db, code: str) -> Library:
    library = Library(name=f"Library {code}", code=code)
    db.add(library)
    db.flush()
    return library


def _user(db, library: Library, role: str, suffix: str) -> User:
    user = User(
        library_id=library.id, email=f"{suffix}-{uuid.uuid4().hex}@example.test",
        password_hash=hash_password("test-password-123"), full_name=suffix, role=role,
    )
    db.add(user)
    db.flush()
    return user


def test_agent_catalog_search_is_library_scoped(db):
    a, b = _library(db, "A01"), _library(db, "B01")
    librarian = _user(db, a, "librarian", "librarian")
    own = Book(library_id=a.id, title="Shared Search Term", isbn="9780000000001")
    foreign = Book(library_id=b.id, title="Shared Search Term", isbn="9780000000002")
    db.add_all([own, foreign])
    db.commit()

    result = execute_tool(db, Ctx(librarian), "scope-test", "search_catalog",
                          {"query": "Shared Search Term", "limit": 500})

    assert [item["id"] for item in result["items"]] == [own.id]
    assert len(result["items"]) <= 25
    assert {tool["name"] for tool in tool_definitions(Ctx(librarian))} >= {
        "request_book_reservation", "request_loan_renewal",
    }


def test_agent_write_is_staged_and_one_time_confirmed(db):
    library = _library(db, "C01")
    librarian = _user(db, library, "librarian", "staff")
    borrower = Member(library_id=library.id, roll_no=f"R-{uuid.uuid4().hex[:8]}",
                      full_name="Waiting borrower", department="CS", semester=2)
    other = Member(library_id=library.id, roll_no=f"R-{uuid.uuid4().hex[:8]}",
                   full_name="Current borrower", department="CS", semester=2)
    book = Book(library_id=library.id, title="Checked out book", isbn=f"978{uuid.uuid4().int % 10**10:010d}")
    db.add_all([borrower, other, book])
    db.flush()
    copy = BookCopy(library_id=library.id, book_id=book.id, barcode=f"C01-{uuid.uuid4().hex[:8]}",
                    status="issued")
    db.add(copy)
    db.flush()
    db.add(Loan(library_id=library.id, copy_id=copy.id, member_id=other.id, issued_by=librarian.id,
                issue_date=local_today(), due_date=local_today() + timedelta(days=7)))
    db.commit()

    staged = execute_tool(db, Ctx(librarian), "confirm-test", "request_book_reservation",
                          {"book_id": book.id, "member_id": borrower.id})
    assert staged["confirmation_required"] is True
    assert db.scalar(select(Reservation.id)) is None

    completed = confirm_pending_action(db, Ctx(librarian), staged["confirmation_token"])
    assert completed["status"] == "waiting"
    assert db.scalar(select(Reservation.member_id).where(Reservation.member_id == borrower.id)) == borrower.id
    with pytest.raises(NotFound):
        confirm_pending_action(db, Ctx(librarian), staged["confirmation_token"])


def test_server_accuracy_score_uses_only_tool_evidence():
    assert score_answer("There are 3 copies available.", ["3 copies are available"]) > 0
    assert score_answer("A completely unrelated unsupported statement.", ["loan policy"]) == 0


def test_library_api_authentication_and_catalog_routes(client):
    login = client.post("/api/auth/login", json={
        "email": "superadmin@example.com", "password": "superadmin123",
    })
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    response = client.get("/api/books?page=1&page_size=5", headers=headers)
    assert response.status_code == 200
    assert isinstance(response.json()["items"], list)


def test_rag_index_and_retrieval_include_shared_but_exclude_other_libraries(db, monkeypatch, tmp_path):
    import lms.rag.index as index_module
    import lms.rag.retriever as retriever_module
    import lms.rag.store as store_module

    library, other = _library(db, "D01"), _library(db, "E01")
    own = KnowledgeDocument(library_id=library.id, doc_type="faq", title="Branch guide",
                            language="en", content="quartz-library-policy allows three renewals",
                            content_hash="")
    shared = KnowledgeDocument(library_id=None, doc_type="library_policy", title="Shared policy",
                               language="en", content="quartz-shared-policy opens on Monday",
                               content_hash="")
    foreign = KnowledgeDocument(library_id=other.id, doc_type="faq", title="Other branch",
                                language="en", content="quartz-foreign-policy opens on Friday",
                                content_hash="")
    db.add_all([own, shared, foreign])
    db.commit()
    embeddings = FakeEmbeddings()
    monkeypatch.setattr(index_module, "get_embeddings", lambda: embeddings)
    monkeypatch.setattr(retriever_module, "get_embeddings", lambda: embeddings)
    monkeypatch.setattr(store_module.settings, "chroma_path", str(tmp_path / "vectors"))
    monkeypatch.setattr(store_module, "_shared_store", None)
    monkeypatch.setattr(store_module, "VectorStore",
                        lambda path=None: store_module.SQLiteVectorStore(path or str(tmp_path / "vectors")))
    index = index_knowledge_documents(db, force=True, library_id=library.id)
    results = retrieve("quartz library policy", library_id=library.id, top_k=10, min_score=0)

    assert index["indexed_documents"] == 2
    assert {result.doc_id for result in results} == {own.id, shared.id}
    assert all(result.library_id in (None, library.id) for result in results)
    get_store().reset()
