"""Safe, additive migrations: each runs once, is recorded in schema_migrations and never drops data."""
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.schema import CreateColumn

import lms.models  # noqa: F401  (registers all tables on Base.metadata)
from lms.db import Base, SessionLocal
from lms.models.logs import SchemaMigration


def _m001_baseline(engine: Engine) -> None:
    """Create every table that does not exist yet (leaves existing tables untouched)."""
    Base.metadata.create_all(engine)


def _m002_additive_sync(engine: Engine) -> None:
    """Upgrade an OLD database: add nullable columns and indexes that the models have but the database lacks."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                # Only nullable (or defaulted) columns can be added without touching existing rows.
                if col.name not in have and (col.nullable or col.server_default is not None):
                    ddl = CreateColumn(col).compile(dialect=engine.dialect)
                    conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {ddl}"))
            existing = {i["name"] for i in insp.get_indexes(table.name)}
            for idx in table.indexes:
                if idx.name not in existing:
                    idx.create(conn, checkfirst=True)


# Ordered list of (version, name, function); append new migrations at the end, never edit old ones.
MIGRATIONS = [(1, "baseline", _m001_baseline), (2, "additive_sync", _m002_additive_sync)]


def run_migrations(engine: Engine) -> list[int]:
    """Apply every migration not yet recorded; returns the versions applied in this run."""
    # The bookkeeping table must exist before we can read it.
    SchemaMigration.__table__.create(engine, checkfirst=True)
    applied_now: list[int] = []
    for version, name, fn in MIGRATIONS:
        with SessionLocal() as db:
            if db.get(SchemaMigration, version):
                continue
        fn(engine)
        with SessionLocal() as db:
            db.add(SchemaMigration(version=version, name=name))
            db.commit()
        applied_now.append(version)
    return applied_now
