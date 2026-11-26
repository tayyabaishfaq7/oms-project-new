OMS — ORGANIZATION MANAGEMENT SYSTEM
====================================

This project contains a FastAPI + SQLAlchemy + PostgreSQL API and a React 18,
TypeScript and Vite frontend. FastAPI serves the production frontend at /app/.

ROLES
-----
• Superadmin: manages organizations and organization-admin accounts. Can view
  organization and employee data, but cannot change employee, attendance,
  leave, department, position, designation, or shift data.
• Admin: manages workforce and reference data inside the organization linked
  to the admin's account.
• Employee: views their own profile, attendance, shifts, and leave requests.

Employees can register only when an admin has already added their email to the
employee roster. The role and organization are assigned by the server.
Admin accounts are created only by a superadmin. New admin accounts receive a
temporary password and must change it at first sign-in.

DATABASE SAFETY AND HR ROLE MIGRATION
-------------------------------------
The application applies an additive, idempotent schema migration at startup.
It adds the required columns/tables, allows employee profiles without login
accounts, and converts existing role='hr' users to role='employee'. Existing
User records are retained; the migration does not invent employee profile
details or delete attendance, leave, or other organization data. An admin must
add each required employee profile. If an unlinked migrated employee account
has the same organization and email, adding that profile links it to the
existing login and preserves its password.

There is no automatic demo seeding on application startup. Do not run the
manual demo seed command against production data. Before deploying this
migration to an existing database, take and verify a database backup:

    pg_dump --format=custom --file=oms-before-rbac.dump "$DATABASE_URL"

Keep the backup outside the application container. Test restoration using a
separate non-production database before relying on the backup.

LOCAL DEVELOPMENT — WINDOWS POWERSHELL
--------------------------------------
Requirements: Python 3.12+, Node.js 22.12+, npm, and PostgreSQL 15+.

1. Create the local environment file if you do not already have one:

       if (!(Test-Path .env)) { Copy-Item .env.example .env }

2. Create a PostgreSQL database named ems_db and edit .env. Set DATABASE_URL
   and a random SECRET_KEY of at least 32 characters. To create the first
   superadmin, set SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD. The app creates
   it only when no superadmin exists. Remove the bootstrap password from the
   environment after the account is created. Keep .env private and uncommitted.

3. Install dependencies and start the API:

       python -m venv .venv
       .\.venv\Scripts\Activate.ps1
       python -m pip install -r requirements.txt
       uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

4. In another PowerShell window, start the frontend:

       Set-Location .\frontend
       npm ci
       npm run dev

Open http://localhost:5173. The API documentation is at
http://localhost:8000/docs and the health endpoint is http://localhost:8000/health.

DEMO DATA FOR LOCAL DEVELOPMENT ONLY
------------------------------------
The seed data is optional and is never loaded automatically. Use a disposable
local database only:

    python -m app.seed

The seed command's `--reset` option deletes seeded organization data. Never
run it against production or any database containing data you need.

DOCKER DESKTOP
-------------
Create ems_db in PostgreSQL and configure DATABASE_URL, PG_USER, PG_PASSWORD,
and SECRET_KEY in .env. Compose connects to a PostgreSQL server on the Windows
host using host.docker.internal:

    docker compose up --build

Open http://localhost:8000/app/. Stop with Ctrl+C. Compose does not seed or
reset database data.

TESTS AND BUILDS
----------------
From the project root:

    python -m pytest tests -q

From frontend:

    npm ci
    npm test
    npm run build

AWS ECS DEPLOYMENT — GITHUB TO ECR TO ECS
-----------------------------------------
Before deployment, follow the backup instructions above and verify that the
backup restores in a separate database. The first deployment applies the
idempotent migration and converts existing HR roles to employee. No demo seed
or reset runs in ECS.

Prerequisites: an AWS account/region, an ECR repository, an ECS cluster and
service, and a task definition with container port 8000. The task must reach
PostgreSQL (for example, RDS) and have permission to read secrets from AWS
Secrets Manager.

1. Push this project to a private or approved GitHub repository. Do not upload
   .env, database dumps, passwords, or API keys. Keep .env.example only.

2. In AWS CloudShell or an approved build machine, clone the repository:

       git clone https://github.com/YOUR_ORG/YOUR_REPOSITORY.git
       cd YOUR_REPOSITORY

3. Set deployment names and sign in to ECR:

       export AWS_REGION=us-east-1
       export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
       export ECR_REPOSITORY=oms-app
       export ECS_CLUSTER=your-ecs-cluster
       export ECS_SERVICE=your-ecs-service
       export IMAGE_URI=$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/$ECR_REPOSITORY
       aws ecr describe-repositories --repository-names "$ECR_REPOSITORY" --region "$AWS_REGION" >/dev/null 2>&1
       if [ $? -ne 0 ]; then aws ecr create-repository --repository-name "$ECR_REPOSITORY" --region "$AWS_REGION"; fi
       aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"

4. Build and push a versioned image:

       export IMAGE_TAG=$(git rev-parse --short HEAD)
       docker build -t "$ECR_REPOSITORY:$IMAGE_TAG" .
       docker tag "$ECR_REPOSITORY:$IMAGE_TAG" "$IMAGE_URI:$IMAGE_TAG"
       docker push "$IMAGE_URI:$IMAGE_TAG"

If Docker is unavailable in CloudShell, run these build and push commands in
AWS CodeBuild or another approved build environment.

5. Register a new ECS task-definition revision using the versioned image URI.
   Configure DATABASE_URL and SECRET_KEY from Secrets Manager. Configure
   SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD only for first-time bootstrap,
   then remove the temporary password from the task definition. Set
   CORS_ORIGINS to the real frontend origin and configure the AI provider/key
   only if needed. Do not set demo-seed or reset variables.

6. Update the ECS service to the new task-definition revision and wait for it:

       aws ecs update-service --cluster "$ECS_CLUSTER" --service "$ECS_SERVICE" --task-definition YOUR_TASK_DEFINITION --region "$AWS_REGION"
       aws ecs wait services-stable --cluster "$ECS_CLUSTER" --services "$ECS_SERVICE" --region "$AWS_REGION"
       aws ecs describe-services --cluster "$ECS_CLUSTER" --services "$ECS_SERVICE" --region "$AWS_REGION"

7. Verify GET /health, open /app/, sign in with the superadmin account, then
   verify an organization admin and an employee account. Check CloudWatch logs
   and the ECS deployment health before routing normal traffic.

AI ASSISTANT
------------
For local Ollama, set LLM_PROVIDER=ollama and install the configured model.
For AWS, use an approved hosted provider and keep provider credentials in
Secrets Manager. The assistant's data tools are read-only and derive each
organization's scope from the authenticated account.
