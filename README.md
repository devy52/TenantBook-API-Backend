# 🏢 TenantBook API

A multi-tenant SaaS booking and appointment management backend built with **FastAPI**, **SQLAlchemy 2.0 (AsyncIO)**, **PostgreSQL (`asyncpg`)**, **Alembic**, and **Redis/Celery**.

[![Tests](https://img.shields.io/badge/tests-passing-brightgreen)]()
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.14-blue)]()
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688)]()
[![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0%20(Async)-red)]()

---

## 📑 Table of Contents

- [Overview](#-overview)
- [Tech Stack](#-tech-stack)
- [Quickstart (Local Setup)](#-quickstart-local-setup)
- [Project Directory Layout](#-project-directory-layout)
- [API Endpoints](#-api-endpoints)
- [Default Demo Accounts](#-default-demo-accounts)
- [Testing](#-testing)
- [Detailed Engineering Logs](#-detailed-engineering-logs)

---

## 🌟 Overview

**TenantBook** provides multi-tenant infrastructure for appointment-based businesses (salons, clinics, consulting agencies, wellness studios).

- **Multi-Tenancy**: Row-level tenant isolation via `tenant_id` on all tenant entities.
- **Async First**: Non-blocking asynchronous pipeline powered by `asyncpg`, async SQLAlchemy sessions, and FastAPI.
- **Authentication & RBAC**: Supabase JWKS verification (`RS256`/`ES256`) + local JWT bearer tokens, role guards (`owner`, `admin`, `staff`), and bcrypt password hashing.
- **Background Workers**: Redis and Celery integration for async tasks.

---

## 🛠️ Tech Stack

| Component | Technology | Description |
| :--- | :--- | :--- |
| **Framework** | FastAPI (`>=0.115.0`) | High-performance async REST API |
| **ASGI Server** | Uvicorn (`>=0.30.0`) | Production ASGI server with hot reload |
| **ORM / DB Driver** | SQLAlchemy 2.0 + asyncpg | Async relational mapping & PostgreSQL driver |
| **Database** | PostgreSQL 16+ | Primary relational database |
| **Migrations** | Alembic (`>=1.13.0`) | Async database migrations |
| **Auth & Security** | python-jose & bcrypt | JWT verification, Supabase JWKS, bcrypt hashing |
| **Task Queue** | Celery 5.4+ & Redis 7+ | Distributed background task execution |

---

## 🚀 Quickstart (Local Setup)

### 1. Clone & Set Up Environment
```bash
# Create and activate virtual environment
python -m venv .venv

# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux/macOS:
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Configure `.env`
```bash
# Copy example configuration
cp .env.example .env   # (or Copy-Item .env.example .env on Windows)
```

### 3. Start Database & Redis (Docker)
```bash
docker compose up -d postgres redis
```

### 4. Run Migrations & Seed Data
```bash
# Apply migrations
alembic upgrade head

# Populate demo tenants and users
python seed.py
```

### 5. Start Development Server
```bash
uvicorn main.py:app --reload --port 8000
```
- **Interactive Swagger UI**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- **ReDoc**: [http://127.0.0.1:8000/redoc](http://127.0.0.1:8000/redoc)
- **Health Check**: [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)

### 6. Start Celery Background Worker (Optional / Async Tasks)
```bash
# Start Celery worker for appointment reminders
celery -A tasks.celery_app worker --loglevel=info
```


---

## 📂 Project Directory Layout

```
tenant_book/
├── alembic/              # Database migration environment & versions
├── app/                  # Application package
│   └── api/              # API route handlers & deps (auth.py, services.py, appointments.py, deps.py)
├── core/                 # Config (config.py), DB Engine (database.py), Security (security.py), Exceptions (exceptions.py), Rate Limiter (rate_limiter.py)
├── models/               # SQLAlchemy ORM models (Tenant, User, Client, Service, Appointment)
├── schemas/              # Pydantic validation & serialization models
├── repositories/         # Data access layer
├── services/             # Business logic layer
├── tasks/                # Celery background tasks
├── tests/                # Automated pytest suite (26 passing tests)
├── docker-compose.yml    # PostgreSQL and Redis services
├── LOGS.md               # Detailed engineering log & historical changelog
├── main.py               # FastAPI application entrypoint
├── requirements.txt      # Python dependencies
└── seed.py               # Database seeder script
```

---

## 🛡️ Centralized Exception & Error Handling

All domain errors, validation failures, and HTTP exceptions are caught and formatted into a uniform JSON error envelope:

```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "Resource not found",
    "details": null
  }
}
```

### Supported Custom Domain Exceptions (`core/exceptions.py`):
- `NotFoundError` $\rightarrow$ HTTP 404, `code: "NOT_FOUND"`
- `ConflictError` $\rightarrow$ HTTP 409, `code: "CONFLICT"`
- `ValidationError` $\rightarrow$ HTTP 422, `code: "VALIDATION_ERROR"`
- `UnauthorizedError` $\rightarrow$ HTTP 401, `code: "UNAUTHORIZED"`
- `ForbiddenError` $\rightarrow$ HTTP 403, `code: "FORBIDDEN"`
- `RateLimitExceededError` $\rightarrow$ HTTP 429, `code: "RATE_LIMIT_EXCEEDED"`
- `AppException` $\rightarrow$ Custom base exception with status code, code, and details

All handlers are registered at application startup via `register_exception_handlers(app)`.

---

## 📖 API Endpoints

| Method | Endpoint | Access | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Liveness probe returning `{ "status": "ok", "db": true }` |
| `POST` | `/auth/signup` | Public | Register new tenant and owner user transactionally |
| `POST` | `/auth/login` | Public | Authenticate user, returns JWT Bearer token |
| `GET` | `/auth/me` | Authenticated | Retrieve current user profile and tenant association |
| `GET` | `/services` | Authenticated | List all services for authenticated tenant |
| `POST` | `/services` | `owner`, `admin` | Create a new service under the tenant |
| `GET` | `/services/{id}` | Authenticated | Get details of a specific service |
| `PUT` | `/services/{id}` | `owner`, `admin` | Update an existing service |
| `DELETE` | `/services/{id}` | **`owner` only** | **Role-guarded**: delete service (staff returns 403) |
| `GET` | `/tenants` | Authenticated | Manage tenant settings |
| `GET` | `/appointments` | Authenticated | Appointment booking management |
| `POST` | `/appointments/public` | **Public (Rate Limited)** | **Token-Bucket Rate Limited**: Customer booking endpoint keyed by `tenant_id` with auto client creation & Celery reminder scheduling |
| `POST` | `/webhooks` | Public/Signed | External webhook receiver |

---

## 🔑 Default Demo Accounts

Default password for all demo accounts: `Password123!`

| Tenant | Name | Role | Email |
| :--- | :--- | :--- | :--- |
| **Glow Hair Salon** (`glow-salon`) | Alice Glow | **Owner** | `owner@glowsalon.com` |
| **Glow Hair Salon** (`glow-salon`) | Bob Cutter | **Staff** | `staff@glowsalon.com` |
| **Zenith Yoga** (`zenith-yoga`) | Maya Lin | **Owner** | `owner@zenithyoga.com` |
| **Zenith Yoga** (`zenith-yoga`) | David Miller | **Staff** | `staff@zenithyoga.com` |

---

## 🧪 Testing

Run the automated test suite with `pytest`:

```bash
pytest tests/ -v
```
*(or run individual test files like `pytest tests/test_reminders_task.py -v`)*


---

## 📜 Detailed Engineering Logs

For in-depth documentation on architectural decisions, milestone changelogs, full file modifications, and the detailed error troubleshooting registry, refer to [`LOGS.md`](file:///d:/PROJS/antigravity/tenant_book/LOGS.md).
