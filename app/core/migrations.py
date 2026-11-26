"""Small, idempotent schema/data migrations for this project (which has no Alembic history)."""
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def apply_migrations(engine: Engine) -> None:
    """Add optional/flag columns, allow pre-added employees, and migrate legacy HR accounts."""
    # One transaction: all steps below are applied together, or none of them are.
    with engine.begin() as connection:
        # Bookkeeping table that records which migration versions were already applied.
        connection.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version VARCHAR(100) PRIMARY KEY, applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        ))
        # Tables that already exist (a brand-new database has none of the old ones yet).
        tables = set(inspect(connection).get_table_names())
        # Columns added after the first release, as table -> {column: SQL definition}.
        # Every column is NOT NULL with a default (or nullable) so existing rows stay valid.
        additions = {
            "organizations": {
                "is_active": "BOOLEAN NOT NULL DEFAULT TRUE",
            },
            "users": {
                "full_name": "VARCHAR(150)",
                "must_change_password": "BOOLEAN NOT NULL DEFAULT FALSE",
            },
            "employees": {
                "is_deleted": "BOOLEAN NOT NULL DEFAULT FALSE",
            },
        }
        # Add each missing column; columns that already exist are skipped, so running this twice does nothing.
        for table, columns in additions.items():
            existing = {column["name"] for column in inspect(connection).get_columns(table)} if table in tables else set()
            for name, definition in columns.items():
                if name not in existing:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))

        # Employees can now exist before they have a login, so employees.user_id must allow NULL (PostgreSQL only; the SQLite test DB is created fresh).
        if connection.dialect.name == "postgresql":
            connection.execute(text("ALTER TABLE employees ALTER COLUMN user_id DROP NOT NULL"))

        # The old 'hr' role was removed: those accounts become normal employees. Rows are kept, nothing is deleted.
        connection.execute(text("UPDATE users SET role = 'employee' WHERE role = 'hr'"))
        # Record that this migration ran (ON CONFLICT DO NOTHING keeps it idempotent).
        connection.execute(text(
            "INSERT INTO schema_migrations (version) VALUES ('2026-10-rbac-v1') "
            "ON CONFLICT (version) DO NOTHING"
        ))
