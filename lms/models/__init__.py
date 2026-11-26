"""Imports every model so Base.metadata knows all tables (needed for migrations and tests)."""
from lms.models.catalog import Author, Book, BookAuthor, BookCopy, Category
from lms.models.circulation import Fine, Loan, Reservation
from lms.models.knowledge import DOC_TYPES, KnowledgeDocument
from lms.models.logs import AgentLog, AuditLog, LoginAttempt, PendingAction, SchemaMigration
from lms.models.tenant import Library, Member, User

__all__ = [
    "AgentLog", "AuditLog", "Author", "Book", "BookAuthor", "BookCopy", "Category", "DOC_TYPES", "Fine",
    "KnowledgeDocument", "Library", "Loan", "LoginAttempt", "Member", "PendingAction", "Reservation",
    "SchemaMigration", "User",
]
