# TenantBook

A robust, multi-tenant booking and scheduling platform built with FastAPI, PostgreSQL (asyncpg + SQLAlchemy 2.0), Redis, and Celery.

---

## 🏗️ Architecture & Features

- **Multi-Tenancy**: Isolated tenant boundaries with foreign key cascading and slug routing.
- **Authentication & RBAC**: JWT Bearer token authentication with role-based access control (`OWNER`, `ADMIN`, `STAFF`).
- **Public Customer Booking**: Public self-service booking with client auto-provisioning.
- **Token-Bucket Rate Limiter**: Redis-backed token bucket algorithm on `/appointments/public` preventing tenant abuse.
- **Double-Booking Overlap Prevention (Two-Layer Defense)**:
  - **Service Layer**: Application-level overlap verification using Allen's Interval Algebra (`start_time < end_time AND end_time > start_time`).
  - **Database Defense-in-Depth**: PostgreSQL / Supabase `EXCLUDE USING gist` exclusion constraint preventing concurrent race conditions.
- **Idempotent Webhooks**: `POST /webhooks` with atomic Redis reservation locks (`webhook:idempotency:{tenant_id}:{event_id}`) guaranteeing single state changes upon duplicate delivery.
- **Centralized Error Handling**: Standard domain exceptions (`NotFoundError`, `ConflictError`, `ValidationError`, etc.) returning uniform JSON error envelopes.
- **Celery Reminders & Crash Resilience**: 
  - Scheduled automated appointment reminders (24 hours prior to appointment).
  - Late acknowledgment (`task_acks_late=True`) and rejection on worker termination (`task_reject_on_worker_lost=True`).
  - Redis idempotency deduplication preventing duplicate message delivery.

---

## 🛡️ Double-Booking Prevention & Postgres GiST Constraint

TenantBook protects against double-booking staff members via a **two-layer defense-in-depth** strategy:

### Layer 1: Service-Layer Overlap Check
Before any appointment is inserted or rescheduled, the application verifies staff availability:
```python
# Check for active appointments that overlap with [start_time, end_time)
Appointment.start_time < end_time AND Appointment.end_time > start_time
```
If an overlap is detected, a clean HTTP 409 `ConflictError` is returned immediately.

### Layer 2: PostgreSQL / Supabase `EXCLUDE USING gist`
To eliminate check-then-act race conditions under concurrent requests, PostgreSQL's storage engine enforces a GiST exclusion constraint:

```sql
-- 1. Enable btree_gist extension (supported natively on Supabase)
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
*Note: `[)` half-open interval ensures that back-to-back adjacent bookings (e.g. 10:00–11:00 and 11:00–12:00) are permitted.*

---

## 📦 Project Structure

```
d:/PROJS/antigravity/tenant_book/
├── alembic/                      # Database migrations
│   └── versions/
│       ├── 2d0a6466d9d3_initial_schema.py
│       └── 0bc5a1a9e914_add_gist_no_overlap_constraint.py
├── app/
│   └── api/
│       ├── appointments.py       # Appointments API, rate limiting & overlap pre-check
│       ├── auth.py               # Auth routes (signup, login, me)
│       ├── deps.py               # Dependency injection & JWT user extraction
│       ├── services.py           # Service CRUD & RBAC role guards (100% test coverage)
│       ├── tenants.py            # Tenant management
│       └── webhooks.py           # Idempotent incoming webhook processor
├── core/
│   ├── config.py                 # Pydantic Settings & environment variables
│   ├── database.py               # Async SQLAlchemy engine & session factory
│   ├── exceptions.py             # Domain exceptions & centralized FastAPI handlers
│   ├── rate_limiter.py           # Atomic Redis Token Bucket rate limiter
│   └── security.py               # Password hashing & JWT generation
├── models/                       # SQLAlchemy declarative models
│   ├── appointment.py
│   ├── client.py
│   ├── service.py
│   ├── tenant.py
│   └── user.py
├── schemas/                      # Pydantic validation models
│   ├── appointment.py
│   ├── client.py
│   ├── service.py
│   ├── tenant.py
│   ├── user.py
│   └── webhook.py
├── tasks/
│   ├── celery_app.py             # Celery broker configuration & settings
│   └── reminders.py              # Celery reminder task with crash resilience
├── tests/                        # Pytest automated test suite (43 tests, 89% total coverage)
│   ├── conftest.py
│   ├── test_appointments_api.py
│   ├── test_auth_and_rbac.py
│   ├── test_auth_isolation.py
│   ├── test_exceptions.py
│   ├── test_isolation.py         # Multi-tenant isolation test suite
│   ├── test_overlap_booking.py   # Overlap prevention & GiST constraint tests
│   ├── test_public_booking_rate_limit.py
│   ├── test_reminders_task.py
│   ├── test_services_coverage.py # Services coverage test suite (100% on services)
│   ├── test_webhooks.py          # Webhook idempotency & state change tests
│   └── test_worker_resilience.py
├── docker-compose.yml
├── main.py                       # FastAPI application entrypoint
└── LOGS.md                       # Complete changelog & validation registry
```

---

## 🚨 Centralized Error Handling

All application errors return a predictable, uniform JSON structure:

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
| `GET` | `/appointments` | Authenticated | Appointment booking management |
| `POST` | `/appointments/public` | **Public (Rate Limited)** | **Token-Bucket Rate Limited & Overlap Checked**: Customer booking endpoint keyed by `tenant_id` with auto client creation & Celery reminder scheduling |
| `POST` | `/webhooks` | **Public / Signed** | **Idempotent Webhooks**: External event receiver with Redis SETNX deduplication |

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

## 🧪 Testing & Coverage

Run the automated test suite with coverage report:

```powershell
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing
```

### Coverage Summary (Target $\ge 80\%$ on Services):
- `app/api/services.py`: **100%** statement coverage ✅
- `app/api/deps.py`: **96%** statement coverage ✅
- `app/api/auth.py`: **93%** statement coverage ✅
- `app/api/webhooks.py`: **92%** statement coverage ✅
- **Total Suite**: **43 / 43 tests passing** with **89% overall coverage** ✅

---

## 📜 Detailed Engineering Logs

For in-depth documentation on architectural decisions, milestone changelogs, full file modifications, and the detailed error troubleshooting registry, refer to [`LOGS.md`](file:///d:/PROJS/antigravity/tenant_book/LOGS.md).
