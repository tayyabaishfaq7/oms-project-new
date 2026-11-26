"""Operational tables: audit log, agent log, login attempts, applied migrations and pending agent actions."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from lms.core.time import now_utc
from lms.db import Base


class AuditLog(Base):
    """Who did what to which record (create/update/deactivate/issue/return/fine payment/waiver/reindex)."""

    __tablename__ = "lms_audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int | None] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("lms_users.id"))
    action: Mapped[str] = mapped_column(String(50), index=True)
    entity: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, index=True)


class AgentLog(Base):
    """One AI assistant turn: question, tools called, answer, accuracy score and any error."""

    __tablename__ = "lms_agent_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int | None] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("lms_users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    conversation_id: Mapped[str] = mapped_column(String(64), index=True)
    question: Mapped[str] = mapped_column(Text)
    tools_json: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    accuracy: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class LoginAttempt(Base):
    """A login try (for the 5-failures-in-15-minutes rate limit)."""

    __tablename__ = "lms_login_attempts"
    __table_args__ = (Index("ix_login_attempts_email_time", "email", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255))
    success: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class SchemaMigration(Base):
    """Which migrations have already been applied to this database."""

    __tablename__ = "lms_schema_migrations"

    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(100))
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class PendingAction(Base):
    """A write requested through the AI that still waits for the same request in a LATER chat turn."""

    __tablename__ = "lms_pending_actions"
    __table_args__ = (Index("ix_pending_conv_user", "conversation_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(ForeignKey("lms_users.id"))
    request_hash: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(40))
    payload: Mapped[str] = mapped_column(Text)
    turn_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | done | expired
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
