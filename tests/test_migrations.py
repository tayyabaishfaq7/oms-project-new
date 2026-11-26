"""Database migration test: an old database (with the removed HR role) is upgraded without losing data."""
from sqlalchemy import create_engine, inspect, text

from app.core.migrations import apply_migrations


# Builds an old-style database, runs apply_migrations, and checks that the hr user became an employee and new columns exist.
def test_legacy_hr_role_migrates_without_deleting_user(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE organizations (id INTEGER PRIMARY KEY, name VARCHAR(150) NOT NULL)"))
        connection.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, organization_id INTEGER, username VARCHAR(50), "
            "email VARCHAR(150), hashed_password VARCHAR(200), role VARCHAR(20), is_active BOOLEAN)"
        ))
        connection.execute(text("CREATE TABLE employees (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL)"))
        connection.execute(text("INSERT INTO organizations (id, name) VALUES (1, 'Legacy Org')"))
        connection.execute(text(
            "INSERT INTO users (id, organization_id, username, email, hashed_password, role, is_active) "
            "VALUES (7, 1, 'legacy-hr', 'legacy@example.com', 'hash', 'hr', 1)"
        ))

    apply_migrations(engine)
    with engine.connect() as connection:
        user = connection.execute(text("SELECT id, role, email FROM users WHERE id = 7")).one()
        columns = {column["name"] for column in inspect(connection).get_columns("employees")}
        assert user.role == "employee"
        assert user.email == "legacy@example.com"
        assert {"is_deleted"} <= columns
    engine.dispose()
