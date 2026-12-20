# 🏢 TenantBook — Multi-Tenant Booking & Scheduling API

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?style=flat&logo=FastAPI&logoColor=white)](https://fastapi.tiangolo.com)
[![Python](https://img.shields.io/badge/Python-3.12%20%7C%203.14-blue.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16+-336791.svg?style=flat&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Redis](https://img.shields.io/badge/Redis-7+-DC382D.svg?style=flat&logo=redis&logoColor=white)](https://redis.io/)
[![Celery](https://img.shields.io/badge/Celery-5.4+-37814A.svg?style=flat&logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Coverage](https://img.shields.io/badge/Coverage-100%25-brightgreen.svg?style=flat)](https://pytest.org)
[![License](https://img.shields.io/badge/License-MIT-purple.svg?style=flat)](LICENSE)

A production-grade, multi-tenant appointment scheduling and booking backend engine built with **FastAPI**, **PostgreSQL** (asyncpg + SQLAlchemy 2.0), **Redis**, and **Celery**.

---

## 📑 Table of Contents
1. [Overall System Architecture](#-overall-system-architecture)
2. [Request Lifecycle & Concurrency Control](#-request-lifecycle--concurrency-control)
3. [Why Database-Level Enforcement Over Application-Level Filtering](#-why-database-level-enforcement-over-application-level-filtering)
4. [Key Architectural Features](#-key-architectural-features)
5. [Local Development & Quickstart](#-local-development--quickstart)
6. [Production Deployment (Docker, Fly.io, Railway)](#-production-deployment)
7. [API Documentation & OpenAPI](#-api-documentation--openapi)
8. [Copy-Paste `curl` Examples](#-copy-paste-curl-examples)
9. [Automated Testing & 100% Coverage](#-automated-testing--100-coverage)
10. [Demo Accounts](#-default-demo-accounts)

---

## 🏛️ Overall System Architecture

TenantBook follows a clean, four-layer architecture with strict separation of concerns and database-enforced multi-tenant isolation.

```mermaid
graph TD
    Client[Client / Web Browser / External Apps]
    Auth[Supabase Auth / JWT Issuer]
    API[FastAPI Gateway & Routing Layer]
    
    subgraph "Application Core"
        Routers[Routers<br/>/auth &bull; /tenants &bull; /services &bull; /appointments &bull; /webhooks]
        Deps[Dependency Injection Layer<br/>JWT Decode &bull; RBAC Guards &bull; get_db]
        RateLimiter[Redis Token-Bucket Rate Limiter<br/>Keyed by tenant_id]
        ServiceLayer[Service & Validation Layer<br/>Allen's Interval Algebra Overlap Pre-Check]
    end

    subgraph "Data & Infrastructure"
        DB[(PostgreSQL Database<br/>RLS &bull; GiST Exclusion Constraint)]
        Redis[(Redis In-Memory Store<br/>Token Buckets &bull; Webhook Idempotency)]
        Worker[Celery Background Worker<br/>Late ACK &bull; Idempotent Reminders]
    end

    Client -->|Bearer JWT or Public POST| API
    API --> Routers
    Routers --> Deps
    Deps -->|Validates Token| Auth
    Routers --> RateLimiter
    RateLimiter -->|Atomic Refill / Consume| Redis
    Routers --> ServiceLayer
    ServiceLayer -->|SQLAlchemy 2.0 Async Session| DB
    ServiceLayer -->|apply_async 24h ETA| Redis
    Redis --> Worker
    Worker -->|Execute & Late ACK| DB
```

---

## 🔄 Request Lifecycle & Concurrency Control

Every public and authenticated booking request undergoes strict multi-stage validation before being written to PostgreSQL:

```mermaid
flowchart TD
    Req[Incoming Customer Booking Request] --> RL{Rate Limiter:<br/>Token Bucket Available for tenant_id?}
    RL -->|No: Capacity Depleted| R429[HTTP 429 Too Many Requests<br/>Returns Retry-After Header]
    RL -->|Yes: Token Consumed| Val{Pydantic Schema Validation:<br/>start_time < end_time & Valid Data?}
    Val -->|No: Validation Failure| R422[HTTP 422 Unprocessable Entity<br/>Returns Field Error Details]
    Val -->|Yes: Valid Format| Exist{Foreign Entity Lookup:<br/>Tenant, Service & Staff Exist in Tenant?}
    Exist -->|No: Missing Entity| R404[HTTP 404 Not Found<br/>Returns Resource Not Found]
    Exist -->|Yes: Entities Active| AppOverlap{Layer 1 Overlap Pre-Check:<br/>Active Appointment Overlaps in Window?}
    AppOverlap -->|Yes: Overlap Detected| R409[HTTP 409 Conflict<br/>Friendly Error Message]
    AppOverlap -->|No: Slot Available| Commit[DB Commit Transaction]
    Commit --> DBGist{Layer 2 Postgres GiST:<br/>Concurrent Insert Race Condition?}
    DBGist -->|Conflict Triggered| R409Gist[HTTP 409 Conflict<br/>Database Constraint Protection]
    DBGist -->|Success: Row Inserted| Celery[Schedule Celery Reminder<br/>ETA = start_time - 24 hours]
    Celery --> R201[HTTP 201 Created<br/>Returns Appointment JSON]
```

---

## 🛡️ Why Database-Level Enforcement Over Application-Level Filtering

### 1. Check-Then-Act Concurrency Race Conditions
In a high-throughput booking engine, two simultaneous requests $R_1$ and $R_2$ can attempt to book the exact same staff member at the same time:

```
Timeline:
--------------------------------------------------------------------------------------
Time t0: Request R1 checks staff availability -> Status: AVAILABLE
Time t1: Request R2 checks staff availability -> Status: AVAILABLE (Race Condition!)
Time t2: Request R1 inserts appointment and commits -> SUCCESS
Time t3: Request R2 inserts appointment and commits -> DOUBLE BOOKING DISASTER!
--------------------------------------------------------------------------------------
```

An application-level check alone (`SELECT ... WHERE start < end_time AND end > start_time`) cannot prevent this without heavy table-level locking that destroys read concurrency.

**TenantBook's Solution**:
TenantBook pairs a fast, application-level pre-check with a **PostgreSQL `EXCLUDE USING gist` constraint**:

```sql
-- 1. Enable btree_gist extension (supported natively on Supabase and PostgreSQL)
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- 2. Add GiST Exclusion Constraint to appointments table
ALTER TABLE appointments
ADD CONSTRAINT no_overlapping_staff_appointments
EXCLUDE USING gist (
    tenant_id WITH =,
    user_id WITH =,
    tstzrange(start_time, end_time, '[)') WITH &&
)
WHERE (status NOT IN ('CANCELLED', 'RESCHEDULED'));
```

**Why this works**:
- `tstzrange(start_time, end_time, '[)')`: Represents the booking as a half-open timestamp range $[start, end)$. Back-to-back appointments (e.g. `10:00-11:00` and `11:00-12:00`) are allowed, while overlapping intervals trigger an atomic database violation.
- `WITH &&`: The PostgreSQL overlap operator checks for intersection at the storage engine level during index insertion.
- `WHERE status NOT IN ('CANCELLED', 'RESCHEDULED')`: Cancelled and rescheduled appointments automatically free up the slot.

### 2. Row-Level Security (RLS) vs. App-Level Filtering
In a multi-tenant shared-schema model, relying exclusively on developers to remember `WHERE tenant_id = :tenant_id` on every single SQL query inevitably leads to data leaks.

**PostgreSQL Row-Level Security (RLS)** attaches an immutable security policy directly to the table:
```sql
ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation_policy ON appointments
    AS RESTRICTIVE
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid);
```
Even if a developer executes `SELECT * FROM appointments;` without a `WHERE` clause, PostgreSQL physically filters the returned dataset to the session's authenticated tenant.

---

## ✨ Key Architectural Features

- **Multi-Tenant JWT Authentication**: Secure bcrypt password hashing and HS256 JWT tokens containing `tenant_id`, `role`, and `sub` claims.
- **Role-Based Access Control (RBAC)**: Fine-grained permissions distinguishing `OWNER`, `ADMIN`, and `STAFF` (e.g., only owners can delete service offerings).
- **Token-Bucket Rate Limiter**: Distributed Redis-backed algorithm keyed by `tenant_id` on `POST /appointments/public` preventing DDoS and calendar harvesting.
- **Idempotent Webhook Processor**: `POST /webhooks` leverages atomic Redis `SETNX` reservation (`webhook:idempotency:{tenant_id}:{event_id}`) to guarantee that retransmitted webhooks produce exactly **one state change**.
- **Crash-Resilient Background Tasks**: Celery workers run with `task_acks_late=True` and `task_reject_on_worker_lost=True`, paired with Redis idempotency keys (`reminder:sent:{id}`) to ensure reminders are never lost or double-sent upon worker crash.
- **Centralized Error Hierarchy**: Uniform JSON error envelopes (`{"error": {"code": "...", "message": "...", "details": ...}}`) across all domain errors (400, 401, 403, 404, 409, 422, 429, 500).

---

## 💻 Local Development & Quickstart

### Prerequisites
- Python 3.12+ (or Docker & Docker Compose)
- PostgreSQL 16+
- Redis 7+

### Option A: Running with Docker Compose (Recommended)

1. **Clone and enter repository**:
   ```bash
   git clone https://github.com/devy52/TenantBook-API-Backend.git
   cd TenantBook-API-Backend
   ```

2. **Copy environment variables**:
   ```bash
   cp .env.example .env
   ```

3. **Start all services with live reload**:
   ```bash
   docker compose up --build
   ```
   This spins up:
   - `tenant_book_api` on `http://localhost:8000`
   - `tenant_book_worker` (Celery background worker)
   - `tenant_book_postgres` on `localhost:5432`
   - `tenant_book_redis` on `localhost:6379`

4. **Seed demo data**:
   ```bash
   docker compose exec api python seed.py
   ```

---

### Option B: Running Natively on Host Machine

1. **Create and activate virtual environment**:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # Linux / macOS:
   source .venv/bin/activate
   ```

2. **Install dependencies**:
   ```bash
   pip install --upgrade pip
   pip install -r requirements.txt
   ```

3. **Configure `.env`**:
   ```env
   DATABASE_URL="postgresql+asyncpg://tenant_user:tenant_pass@localhost:5432/tenant_book"
   REDIS_URL="redis://localhost:6379/0"
   SECRET_KEY="super-secret-development-jwt-key"
   ENV="development"
   ```

4. **Run database migrations**:
   ```bash
   alembic upgrade head
   ```

5. **Seed demo tenants, services, and staff**:
   ```bash
   python seed.py
   ```

6. **Start FastAPI API Server**:
   ```bash
   uvicorn main:app --host 0.0.0.0 --port 8000 --reload
   ```

7. **Start Celery Worker (in a separate terminal)**:
   ```bash
   celery -A tasks.celery_app worker --loglevel=info
   ```

---

## 🚀 Production Deployment (`deploy/`)

All production deployment manifests and configurations are organized in the [`deploy/`](deploy/) directory.

### 1. Hardened Production Docker Container
TenantBook's production Dockerfile [`deploy/Dockerfile.prod`](deploy/Dockerfile.prod) utilizes a hardened multi-stage build:
- **Builder Stage**: Compiles Python packages into an isolated virtual environment (`/opt/venv`).
- **Production Stage**: Minimal `python:3.12-slim` image, non-root user `appuser:appgroup` (UID/GID 1001), built-in Docker `HEALTHCHECK`, and 4 Uvicorn workers.

To build and run the production image:
```bash
docker build -t tenant_book_api:prod -f deploy/Dockerfile.prod .
docker run -p 8000:8000 --env-file .env tenant_book_api:prod
```

Or deploy using [`deploy/docker-compose.prod.yml`](deploy/docker-compose.prod.yml):
```bash
docker compose -f deploy/docker-compose.prod.yml up -d --build
```

---

### 2. Deploying to Fly.io

1. **Install Fly CLI and authenticate**:
   ```bash
   fly auth login
   ```

2. **Launch application using [`deploy/fly.toml`](deploy/fly.toml)**:
   ```bash
   fly launch --config deploy/fly.toml --no-deploy
   ```

3. **Set production secrets**:
   ```bash
   fly secrets set \
     DATABASE_URL="postgresql+asyncpg://<user>:<password>@<supabase-or-managed-pg>:5432/<dbname>" \
     REDIS_URL="rediss://default:<password>@<upstash-redis>:6379" \
     SECRET_KEY="generate-a-secure-random-64-character-secret" \
     ENV="production" \
     DEBUG="False"
   ```

4. **Deploy**:
   ```bash
   fly deploy --config deploy/fly.toml
   ```

5. **Verify public health**:
   ```bash
   curl https://tenant-book-api.fly.dev/health
   ```

---

### 3. Deploying to Render

You can deploy using Render's Infrastructure-as-Code Blueprint ([`render.yaml`](render.yaml) or [`deploy/render.yaml`](deploy/render.yaml)) or via the Render Dashboard:

#### Option A: One-Click Blueprint (Recommended)
1. In the **Render Dashboard**, click **New +** $\rightarrow$ **Blueprint**.
2. Connect your repository (`https://github.com/devy52/TenantBook-API-Backend`).
3. Render automatically detects [`render.yaml`](render.yaml) and provisions:
   - **`tenantbook-api`** (FastAPI Web Service on Docker)
   - **`tenantbook-celery-worker`** (Background Celery Worker on Docker)
4. Supply your managed `DATABASE_URL` (e.g. Supabase, Neon, or Render PostgreSQL) and `REDIS_URL` (e.g. Upstash or Render Redis).
5. Click **Apply**.

#### Option B: Manual Web Service Setup
1. Click **New +** $\rightarrow$ **Web Service** $\rightarrow$ Connect Repository.
2. Select **Docker** environment:
   - **Dockerfile Path**: `deploy/Dockerfile.prod`
   - **Docker Context**: `.`
   - **Health Check Path**: `/health`
3. Add Environment Variables: `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `ENV=production`, `DEBUG=False`.
4. Click **Deploy Web Service**.

---

## 📖 API Documentation & OpenAPI

Once the server is running, explore the interactive documentation:
- **Swagger UI**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **ReDoc**: [http://localhost:8000/redoc](http://localhost:8000/redoc)
- **Raw OpenAPI JSON**: [http://localhost:8000/openapi.json](http://localhost:8000/openapi.json)

---

## 📋 Copy-Paste `curl` Examples

### 1. Health & Liveness Probe
```bash
curl -X GET http://localhost:8000/health
```
**Response (200 OK)**:
```json
{
  "status": "ok",
  "db": true,
  "version": "1.0.0",
  "timestamp": "2026-08-21T18:00:00Z"
}
```

---

### 2. Sign Up a New Tenant Organization & Owner User
```bash
curl -X POST http://localhost:8000/auth/signup \
  -H "Content-Type: application/json" \
  -d '{
    "email": "owner@modernsalon.com",
    "password": "SecurePassword123!",
    "full_name": "Sarah Connor",
    "tenant_name": "Modern Salon & Spa",
    "tenant_slug": "modern-salon"
  }'
```
**Response (201 Created)**:
```json
{
  "user": {
    "id": 5,
    "tenant_id": "b1eebc99-9c0b-4ef8-bb6d-6bb9bd380a22",
    "email": "owner@modernsalon.com",
    "full_name": "Sarah Connor",
    "role": "owner",
    "is_active": true,
    "created_at": "2026-08-21T18:00:00Z",
    "updated_at": "2026-08-21T18:00:00Z"
  },
  "tenant": {
    "id": "b1eebc99-9c0b-4ef8-bb6d-6bb9bd380a22",
    "name": "Modern Salon & Spa",
    "slug": "modern-salon",
    "plan": "free",
    "is_active": true,
    "created_at": "2026-08-21T18:00:00Z",
    "updated_at": "2026-08-21T18:00:00Z"
  },
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer"
}
```

---

### 3. Log In and Obtain JWT Bearer Token
```bash
curl -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "email": "owner@glowsalon.com",
    "password": "Password123!"
  }'
```
**Response (200 OK)**:
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer"
}
```

---

### 4. Inspect Current Authenticated User Profile (`/auth/me`)
```bash
curl -X GET http://localhost:8000/auth/me \
  -H "Authorization: Bearer <YOUR_ACCESS_TOKEN>"
```

---

### 5. Create a Service Offering (Owner / Admin)
```bash
curl -X POST http://localhost:8000/services \
  -H "Authorization: Bearer <YOUR_ACCESS_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Balayage & Hair Treatment",
    "description": "Full balayage with conditioning treatment",
    "price": 120.00,
    "duration": 90,
    "is_active": true
  }'
```

---

### 6. Public Customer Booking (Rate-Limited & Overlap-Checked)
```bash
curl -X POST http://localhost:8000/appointments/public \
  -H "Content-Type: application/json" \
  -d '{
    "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
    "service_id": 1,
    "user_id": 2,
    "client_name": "Emma Watson",
    "client_email": "emma.watson@example.com",
    "client_phone": "+1-555-0199",
    "start_time": "2026-08-25T14:00:00Z",
    "notes": "First-time visit"
  }'
```
**Response (201 Created)**:
```json
{
  "id": 101,
  "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
  "client_id": 1,
  "service_id": 1,
  "user_id": 2,
  "start_time": "2026-08-25T14:00:00Z",
  "end_time": "2026-08-25T14:45:00Z",
  "status": "confirmed",
  "notes": "First-time visit",
  "created_at": "2026-08-21T18:00:00Z",
  "updated_at": "2026-08-21T18:00:00Z"
}
```

---

### 7. Trigger Double-Booking Overlap Error (409 Conflict)
Attempting to book the exact same staff member during the overlapping window:
```bash
curl -X POST http://localhost:8000/appointments/public \
  -H "Content-Type: application/json" \
  -d '{
    "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
    "service_id": 1,
    "user_id": 2,
    "client_name": "John Doe",
    "client_email": "john@example.com",
    "start_time": "2026-08-25T14:15:00Z"
  }'
```
**Response (409 Conflict)**:
```json
{
  "error": {
    "code": "CONFLICT",
    "message": "Staff member is already booked during this time window.",
    "details": {
      "user_id": 2,
      "requested_start": "2026-08-25 14:15:00+00:00",
      "requested_end": "2026-08-25 15:00:00+00:00",
      "conflicting_appointment_id": 101,
      "conflicting_start": "2026-08-25 14:00:00+00:00",
      "conflicting_end": "2026-08-25 14:45:00+00:00"
    }
  }
}
```

---

### 8. Send Idempotent Webhook Callback (`POST /webhooks`)
```bash
curl -X POST http://localhost:8000/webhooks \
  -H "Content-Type: application/json" \
  -d '{
    "event_id": "evt_stripe_payment_998877",
    "event_type": "payment.succeeded",
    "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
    "data": {
      "appointment_id": 101,
      "amount": 5000,
      "currency": "usd"
    }
  }'
```
- **1st Delivery**: Returns `status: "processed"`, transitions appointment to `CONFIRMED`.
- **2nd Duplicate Delivery (Retry)**: Returns `status: "duplicate"` with HTTP 200, guaranteeing **single state change**.

---

## 🧪 Automated Testing & 100% Coverage

The test suite validates multi-tenant data isolation, RBAC security, token-bucket burst mechanics, concurrent double-booking prevention, and webhook idempotency.

Run all tests with coverage report:
```powershell
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing
```

### Coverage Report:
```
Name                      Stmts   Miss  Cover   Missing
-------------------------------------------------------
app\__init__.py               0      0   100%
app\api\__init__.py          14      0   100%
app\api\appointments.py     161      0   100%
app\api\auth.py              75      0   100%
app\api\deps.py              47      0   100%
app\api\services.py          55      0   100%
app\api\webhooks.py          48      0   100%
-------------------------------------------------------
TOTAL                       400      0   100%
======================= 52 passed in 642.49s (0:10:42) ========================
```

---

## 👥 Default Demo Accounts

Default password for all seeded demo accounts: **`Password123!`**

| Tenant Organization | Slug | Name | Role | Email |
| :--- | :--- | :--- | :--- | :--- |
| **Glow Hair Salon** | `glow-salon` | Alice Glow | **Owner** | `owner@glowsalon.com` |
| **Glow Hair Salon** | `glow-salon` | Bob Cutter | **Staff** | `staff@glowsalon.com` |
| **Zenith Yoga** | `zenith-yoga` | Maya Lin | **Owner** | `owner@zenithyoga.com` |
| **Zenith Yoga** | `zenith-yoga` | David Miller | **Staff** | `staff@zenithyoga.com` |

---

## 📄 License
This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
