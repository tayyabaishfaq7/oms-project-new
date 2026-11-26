"""Knowledge base table: documents (summaries, reviews, policies ...) that the RAG pipeline indexes."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from lms.db import Base

# Allowed document types (also used for validation in the API and the importer).
DOC_TYPES = ("summary", "table_of_contents", "author_bio", "review", "reading_guide", "library_policy", "faq")


class KnowledgeDocument(Base):
    """One source document. library_id NULL means shared by every branch (e.g. borrowing policy)."""

    __tablename__ = "lms_knowledge_documents"
    __table_args__ = (
        CheckConstraint(
            "doc_type IN ('summary','table_of_contents','author_bio','review','reading_guide','library_policy','faq')",
            name="ck_knowledge_doc_type",
        ),
        Index("ix_knowledge_library_type", "library_id", "doc_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int | None] = mapped_column(ForeignKey("lms_books.id"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("lms_authors.id"))  # set for author_bio documents
    library_id: Mapped[int | None] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(255))
    language: Mapped[str] = mapped_column(String(10), default="en")  # en | ur | ur-Latn (Roman Urdu)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime)
