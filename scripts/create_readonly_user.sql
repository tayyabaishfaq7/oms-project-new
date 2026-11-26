-- OPTIONAL (recommended for production): a database user that can ONLY READ.
-- The AI agents then connect with it (AGENT_DATABASE_URL), so even a bug could never write or delete data.
-- Run once as the owner (postgres / omsadmin), for example in pgAdmin's Query Tool on the OMS database:

-- (1) create the read-only login
CREATE USER oms_agent_ro WITH PASSWORD 'CHANGE_ME_STRONG_PASSWORD';
GRANT CONNECT ON DATABASE ems_db TO oms_agent_ro;          -- on AWS RDS the database name is: postgres
GRANT USAGE ON SCHEMA public TO oms_agent_ro;
GRANT SELECT ON organizations, departments, positions, designations, shifts, employees, attendance, leave_requests
      TO oms_agent_ro;                                       -- no access to users (password hashes) at all
-- the agents also read users.username / users.role in get_employee, so allow only those two columns:
GRANT SELECT (id, username, role) ON users TO oms_agent_ro;

-- Then set in .env / the ECS task definition:
-- AGENT_DATABASE_URL=postgresql+psycopg2://oms_agent_ro:CHANGE_ME_STRONG_PASSWORD@HOST:5432/ems_db
