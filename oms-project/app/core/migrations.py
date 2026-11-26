"""Small, idempotent schema/data migrations for this project (which has no Alembic history)."""
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def apply_migrations(engine: Engine) -> None:
    """Add optional/flag columns, allow pre-added employees, and migrate legacy HR accounts."""
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version VARCHAR(100) PRIMARY KEY, applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        ))
        tables = set(inspect(connection).get_table_names())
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
        for table, columns in additions.items():
            existing = {column["name"] for column in inspect(connection).get_columns(table)} if table in tables else set()
            for name, definition in columns.items():
                if name not in existing:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))

        if connection.dialect.name == "postgresql":
            connection.execute(text("ALTER TABLE employees ALTER COLUMN user_id DROP NOT NULL"))

        connection.execute(text("UPDATE users SET role = 'employee' WHERE role = 'hr'"))
        connection.execute(text(
            "INSERT INTO schema_migrations (version) VALUES ('2026-10-rbac-v1') "
            "ON CONFLICT (version) DO NOTHING"
        ))
