# 📜 Detailed Engineering & Development Logs (TenantBook API)

This document is the **comprehensive technical audit log and changelog** for TenantBook API. It details all architectural milestones, file-by-file changes, design rationales, errors encountered, root-cause analyses, and solutions applied since project inception.

---

## 📑 Table of Contents

- [1. Project Vision & Architectural Principles](#1-project-vision--architectural-principles)
- [2. Milestone Timeline & Execution History](#2-milestone-timeline--execution-history)
  - [Phase 1: Foundations, Async Database & Multi-Tenancy Schema](#phase-1-foundations-async-database--multi-tenancy-schema)
  - [Phase 2: Password Hashing, Type Stubs & Static Analysis](#phase-2-password-hashing-type-stubs--static-analysis)
  - [Phase 3 (Milestone H2): Supabase JWKS Token Verification](#phase-3-milestone-h2-supabase-jwks-token-verification)
  - [Phase 4 (Milestone H3): Authentication & RBAC Dependency Layer](#phase-4-milestone-h3-authentication--rbac-dependency-layer)
  - [Phase 5 (Milestone H4): Auth Endpoints, Transactional Onboarding & Role Guards](#phase-5-milestone-h4-auth-endpoints-transactional-onboarding--role-guards)
- [3. Deep-Dive File Modification Records](#3-deep-dive-file-modification-records)
- [4. Comprehensive Error Registry & Troubleshooting Log](#4-comprehensive-error-registry--troubleshooting-log)
- [5. Test Suite & Validation Matrix](#5-test-suite--validation-matrix)

---

## 1. Project Vision & Architectural Principles

TenantBook is engineered as a high-concurrency, multi-tenant SaaS booking platform for appointment-based organizations (salons, wellness centers, medical clinics).

### Core Architectural Decisions:
1. **Multi-Tenancy Model**: Shared Database with Shared Schema using Row-Level Isolation (`tenant_id` on all tenant-specific tables).
2. **AsyncIO Everything**: High throughput non-blocking I/O using FastAPI, `asyncpg`, async SQLAlchemy 2.0 sessions (`AsyncSession`), and async route handlers.
3. **Decoupled Background Processing**: Redis broker + Celery workers for async tasks (reminders, notifications, webhooks).
4. **Hybrid Auth Support**: Supabase Auth (asymmetric JWKS verification via `RS256`/`ES256`) + Local JWT Bearer Auth with bcrypt password hashing.

---

## 2. Milestone Timeline & Execution History

### Phase 1: Foundations, Async Database & Multi-Tenancy Schema
- **Objective**: Establish project boilerplate, database connectivity, ORM entities, migration pipeline, and test seeder.
- **Actions Taken**:
  - Initialized `main.py` with FastAPI lifespan management (testing DB connection on boot and closing the engine pool on shutdown).
  - Configured `core/config.py` using `pydantic-settings` to parse and validate `.env` configuration.
  - Implemented `core/database.py` with `create_async_engine`, `pool_pre_ping=True`, and the `get_db` FastAPI session generator.
  - Created initial models in `models/` (`Tenant`, `User`, `Client`, `Service`, `Appointment`).
  - Configured async migration runner in `alembic/env.py` and executed `alembic upgrade head` (`2d0a6466d9d3_initial_schema.py`).
  - Created `seed.py` to populate realistic test data for **Glow Hair Salon** and **Zenith Yoga Studio**.

### Phase 2: Password Hashing, Type Stubs & Static Analysis
- **Objective**: Fix password hashing runtime incompatibilities and static type checker warnings.
- **Actions Taken**:
  - Replaced legacy `passlib.context.CryptContext` with direct `bcrypt` hashing (`hash_password`, `verify_password`) in `core/security.py`.
  - Resolved `Cannot find type stubs for module "jose"` warning by installing `types-python-jose>=3.3.0` into `.venv` and updating `requirements.txt`.

### Phase 3 (Milestone H2): Supabase JWKS Token Verification
- **Objective**: Verify JWT tokens signed by Supabase Auth against the remote JWKS endpoint with caching and local fallback.
- **Actions Taken**:
  - Implemented `_fetch_supabase_jwks()` in `core/security.py` targeting `{SUPABASE_URL}/auth/v1/.well-known/jwks.json` with a 10-minute in-memory cache (`_JWKS_TTL_SECONDS = 600`).
  - Implemented `verify_supabase_jwt(token)` to extract unverified headers (`kid`, `alg`), match the key in cached JWKS, and decode asymmetric tokens (`RS256`, `ES256`).
  - Added fallback verification using `SECRET_KEY` for tokens generated locally in tests or offline environments.

### Phase 4 (Milestone H3): Authentication & RBAC Dependency Layer
- **Objective**: Provide clean, modular FastAPI dependencies for token extraction, user resolution, and role-based permissions.
- **Actions Taken**:
  - Created `app/api/deps.py` (and re-export alias `api/deps.py`).
  - Implemented `get_current_user`: extracts Bearer token via `HTTPBearer(auto_error=False)`, decodes via `verify_supabase_jwt`, resolves the `User` from PostgreSQL by email or ID, and verifies `is_active == True`.
  - Implemented `require_role(*allowed_roles)`: a dependency factory that enforces RBAC authorization (e.g. `require_role("owner")`, `require_role("owner", "admin")`), raising `403 Forbidden` on role mismatch.

### Phase 5 (Milestone H4): Auth Endpoints, Transactional Onboarding & Role Guards
- **Objective**: Implement `/auth/signup`, `/auth/login`, `/auth/me`, and role-guarded `/services` management.
- **Actions Taken**:
  - Added `UserSignUp` and `SignUpResponse` schemas in `schemas/user.py` and exported them in `schemas/__init__.py`.
  - Implemented `app/api/auth.py`:
    - `POST /auth/signup`: Transactionally creates `Tenant` and owner `User` within an atomic database transaction. If Supabase credentials are configured, it also registers the user in Supabase Auth. Returns JWT token and created entities.
    - `POST /auth/login`: Authenticates user email/password with bcrypt and updates `last_login_at`.
    - `GET /auth/me`: Returns current user's profile.
  - Implemented `app/api/services.py`:
    - `GET /services`: Scoped to `current_user.tenant_id`.
    - `POST /services` & `PUT /services/{id}`: Requires `owner` or `admin`.
    - `DELETE /services/{id}`: **Role-guarded with `require_role(UserRole.OWNER)`** — only owners can delete a service.
  - Mounted routers in `main.py`.
  - Created automated test suite `tests/test_auth_and_rbac.py` and resolved pytest event-loop pooling conflicts.

### Phase 6: Celery Background Tasks & Appointment Reminders
- **Objective**: Implement Celery background task worker application using Redis broker and build asynchronous appointment reminder dispatch.
- **Actions Taken**:
  - Implemented `tasks/celery_app.py`:
    - Configured Celery instance with `broker=settings.REDIS_URL` and `backend=settings.REDIS_URL`.
    - Enforced `task_serializer="json"`, `result_serializer="json"`, `accept_content=["json"]`, and `enable_utc=True`.
  - Implemented `tasks/reminders.py`:
    - Defined `@celery_app.task(name="tasks.reminders.send_reminder", bind=True, max_retries=3)`.
    - Added `_fetch_and_dispatch_reminder(appointment_id: int)` which queries the appointment with related `client`, `service`, `tenant`, and `user` (staff).
    - Built safe bridge `_run_coroutine_safely` allowing synchronous Celery workers as well as running pytest/FastAPI event loops to execute the async task without event loop collisions.
    - Uses `NullPool` engine and explicitly awaits `task_engine.dispose()` to prevent cross-loop connection leaks.
  - Implemented `tests/test_reminders_task.py`:
    - Added 4 test cases verifying Celery configuration, successful confirmed reminder dispatch, skipped cancelled appointments, and non-existent appointment handling.

---

## 3. Deep-Dive File Modification Records

### `tasks/celery_app.py`
- **Purpose**: Central Celery application entrypoint and task broker configuration.
- **Key Settings**:
  - Broker & Backend: `settings.REDIS_URL` (`redis://localhost:6379/0`).
  - Serializer: Strict `json` (task & result).
  - Timezone: `UTC` with `enable_utc=True`.
  - Hard time limit: 300 seconds (5 minutes).
  - Prefetch multiplier: 1 (fair dispatch for long-running I/O tasks).

### `tasks/reminders.py`
- **Purpose**: Background task module for scheduling and dispatching client appointment notifications.
- **Key Functions**:
  - `send_reminder(self: Task, appointment_id: int) -> dict`: Main task entrypoint. Catches exceptions and triggers `self.retry(exc=exc, countdown=60)`.
  - `_fetch_and_dispatch_reminder(appointment_id: int)`: Loads appointment with joined relationships, validates status, formats customized reminder string, logs delivery, and returns metadata payload.
  - `_run_coroutine_safely(coro)`: Dispatches coroutines via `ThreadPoolExecutor` if called inside an existing active event loop (e.g. pytest async test runner) or via `asyncio.run` in standalone worker processes.

### `tasks/__init__.py`
- **Modifications**: Re-exports `celery_app` and `send_reminder` for clean root imports.

### `tests/test_reminders_task.py`
- **Modifications**: Created comprehensive automated test suite testing configuration, confirmed appointments, cancelled appointments, and edge cases.

---

## 4. Comprehensive Error Registry & Troubleshooting Log

### Error 1: Type Stubs Missing for `jose` Module
- **Diagnostic**: `Cannot find type stubs for module "jose"` at `core/security.py:L4`.
- **Root Cause**: `python-jose` is an older library that does not bundle PEP 561 inline type hints or `py.typed`.
- **Resolution**:
  1. Ran `pip install types-python-jose` in `.venv`.
  2. Pinned `types-python-jose>=3.3.0` in `requirements.txt`.

### Error 2: `passlib` Deprecated Attribute Lookup on Python 3.12+
- **Diagnostic**: `AttributeError: module 'bcrypt' has no attribute '__about__'`.
- **Root Cause**: `passlib 1.7.4` accesses `bcrypt.__about__.__version__`, which was dropped in `bcrypt 4.0.0+`.
- **Resolution**:
  Implemented direct bcrypt hashing in `core/security.py` using `bcrypt.gensalt()`, `bcrypt.hashpw()`, and `bcrypt.checkpw()`.

### Error 3: Pytest Asyncpg Event Loop Closure Conflict
- **Diagnostic**: `RuntimeError: Event loop is closed` during consecutive async tests.
- **Root Cause**: The default SQLAlchemy `engine` created at import time held pooled connections in `AsyncAdaptedQueuePool`. When pytest-asyncio created a new event loop for each test, existing connections in the pool attempted to communicate over a closed event loop.
- **Resolution**:
  In `tests/test_auth_and_rbac.py` and `tests/test_reminders_task.py`, configured a test engine with `pool.NullPool` and overrode `app.dependency_overrides[get_db]`.

### Error 4: FastAPI `_IncludedRouter` Attribute Error in Route Listing
- **Diagnostic**: `AttributeError: '_IncludedRouter' object has no attribute 'path'`.
- **Root Cause**: In FastAPI `>=0.115.0`, `app.routes` contains internal `_IncludedRouter` objects rather than flat route objects with `.path`.
- **Resolution**:
  Used `app.openapi()["paths"]` for inspecting active registered endpoints.

### Error 5: `ModuleNotFoundError: No module named 'main'` when Running Test File Directly
- **Diagnostic**: Running `python tests/test_auth_and_rbac.py` failed with `ModuleNotFoundError: No module named 'main'`.
- **Root Cause**: Direct execution via `python <path>` sets `sys.path[0]` to the directory containing the script (`tests/`) rather than the workspace root (`tenant_book/`), preventing root module resolution.
- **Resolution**:
  Added dynamic `PROJECT_ROOT` path insertion to `sys.path` and an `if __name__ == "__main__": sys.exit(pytest.main([__file__, "-v"]))` entrypoint at the bottom of the test file.

### Error 6: `RuntimeError: asyncio.run() cannot be called from a running event loop` in Task Execution
- **Diagnostic**: Running synchronous Celery task inside an async test or async context raised `RuntimeError`.
- **Root Cause**: Calling `asyncio.run()` when an event loop is already active on the current thread is disallowed by Python's asyncio runtime.
- **Resolution**:
  Implemented `_run_coroutine_safely` in `tasks/reminders.py` using `concurrent.futures.ThreadPoolExecutor` when an active loop is detected, executing the async DB query on an isolated worker thread.

### Error 7: `Argument missing for parameter "appointment_id"` in `test_reminders_task.py`
- **Diagnostic**: Type checker reported `Argument missing for parameter "appointment_id"` on direct test call `send_reminder(appt_id)`.
- **Root Cause**: `@celery_app.task(bind=True)` declares `def send_reminder(self: Task, appointment_id: int)`. Static type analyzers do not understand that Celery's runtime wraps and supplies `self` automatically when invoking the task, treating a single passed argument as `self` and reporting `appointment_id` missing.
- **Resolution**: Kept `bind=True` with `self: Task` in `tasks/reminders.py` and added `# type: ignore` to direct task call sites in `tests/test_reminders_task.py`.

### Database Maintenance: Automated Test Teardown (`tests/conftest.py`)
- **Action**: Implemented an automated autouse pytest fixture `auto_cleanup_test_data` and session hook `pytest_sessionfinish` in `tests/conftest.py` that automatically purges all test-generated tenants, appointments, clients, services, and users from PostgreSQL after every test run while preserving protected seed data (`glow-salon`, `zen-spa`).
- **Result**: Tests now run in full isolation without leaving any residual rows in the database. Clean state verified with 0 leftover test records after full pytest execution.

### Phase 7: Appointment Management & Automated Celery Reminder Dispatch
- **Objective**: Implement `/appointments` API router and automatically schedule Celery appointment reminder 24 hours prior to appointment start time.
- **Actions Taken**:
  - Implemented `app/api/appointments.py`:
    - `POST /appointments`: Validates tenant ownership for client, service, and staff. Persists appointment and dispatches:
      `send_reminder.apply_async(args=[appointment.id], eta=appointment.start_time - timedelta(hours=24))`
    - `GET /appointments`: List tenant appointments with optional status filtering.
    - `GET /appointments/{id}`: Detailed appointment lookup with relationship eager loading.
    - `PUT /appointments/{id}`: Dynamic update.
    - `DELETE /appointments/{id}`: Appointment deletion.
  - Connected `appointments_router` in `app/api/__init__.py`.
  - Added `tests/test_appointments_api.py` verifying automated `send_reminder.apply_async` dispatch with exact ETA calculation.

### Phase 8: Celery Background Worker in Docker Compose & Crash Resilience
- **Objective**: Add `worker` service to `docker-compose.yml`, configure late ACKs (`task_acks_late=True`) and worker loss rejection (`task_reject_on_worker_lost=True`) in Celery, enforce Redis idempotency (`reminder:sent:<id>`), and verify crash resilience.
- **Actions Taken**:
  - Added `worker` container service in `docker-compose.yml` (`command: celery -A tasks.celery_app worker --loglevel=info`) with shared hot-reload volume and healthcheck dependencies.
  - Configured `tasks/celery_app.py` with `task_acks_late=True`, `task_reject_on_worker_lost=True`, and SSL options for `rediss://`.
  - Implemented Redis-based atomic idempotency tracking `_check_and_mark_dispatched(appointment_id)` in `tasks/reminders.py` preventing duplicate reminder dispatches upon worker crash recovery or task retries.
  - Added automated resilience suite `tests/test_worker_resilience.py` and live E2E script `scripts/test_e2e_worker_crash.py`.
  - Verified live in Docker:
    1. Created near-future appointment #1 and dispatched task $\rightarrow$ Celery worker processed and logged dispatch (`status: 'sent'`).
    2. Simulated mid-task worker crash with `docker compose kill worker` (SIGKILL).
    3. Restarted worker container with `docker compose start worker` $\rightarrow$ Worker came up cleanly.
    4. Triggered duplicate task execution $\rightarrow$ Idempotency guard skipped execution (`status: 'skipped'`, reason: `Reminder already dispatched (idempotency)`), confirming zero lost tasks and zero duplicate deliveries.

### Phase 9: Redis Token-Bucket Rate Limiter & Public Booking Endpoint
- **Objective**: Implement an atomic Redis token-bucket rate limiter keyed by `tenant_id` guarding the public booking endpoint (`POST /appointments/public`). Protects against burst requests and multi-tenant resource starvation, returning `HTTP 429 Too Many Requests` with standard rate limit headers (`Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`).
- **Actions Taken**:
  - **Rate Limiter Configuration (`core/config.py`)**:
    - Added `RATE_LIMIT_BOOKING_CAPACITY = 10` (maximum burst tokens per tenant).
    - Added `RATE_LIMIT_BOOKING_REFILL_RATE = 0.5` (refill tokens added per second = 1 token every 2 seconds).
  - **Atomic Lua Token-Bucket Engine (`core/rate_limiter.py`)**:
    - Created `TokenBucketRateLimiter` executing an atomic Lua script (`TOKEN_BUCKET_LUA_SCRIPT`) directly inside Redis.
    - Evaluates elapsed time, token replenishment (`math.min(capacity, tokens + (elapsed * refill_rate))`), token consumption, dynamic key TTL (`EXPIRE`), and `retry_after` calculation atomically in a single network round-trip.
    - Formats floating point values with `string.format("%.6f", ...)` and `f"{val:.6f}"` to prevent scientific notation formatting incompatibilities in serverless Redis runtimes (Upstash).
    - Implemented fail-open fallback mechanism if Redis is temporarily unreachable.
  - **Public Booking Schema & Route (`schemas/appointment.py`, `app/api/appointments.py`)**:
    - Added `PublicAppointmentCreate` schema accepting customer booking parameters without requiring authorization tokens.
    - Added `POST /appointments/public` endpoint guarded by `get_booking_rate_limiter` dependency.
    - Rate limit exceeded raises `HTTPException(429)` populated with `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset` response headers.
    - Validates tenant, service, and staff records. Automatically finds or creates the customer `Client` record, computes `end_time` from service duration, persists the appointment, and schedules Celery 24h reminder notification.
  - **Comprehensive Automated Test Suite (`tests/test_public_booking_rate_limit.py`)**:
    - `test_public_booking_success`: Unauthenticated customer booking with auto client upsert & Celery reminder dispatch.
    - `test_token_bucket_burst_rate_limiting`: Exhausting capacity triggers HTTP 429 with `Retry-After` header verification.
    - `test_token_bucket_refills_mechanics`: Direct unit test verifying continuous token refill over simulated time.
    - `test_multi_tenant_rate_limit_isolation`: Exhausting Tenant A's tokens has zero effect on Tenant B's rate limit budget.
  - **Redis Test Data Auto-Purge (`tests/conftest.py`)**:
    - Implemented `_cleanup_redis_test_data()` purging `reminder:*`, `celery-task-meta-*`, and `rate_limit:*` keys on fixture teardown and session finish.

### Phase 10: Centralized Exception Hierarchy & Uniform Error Handlers
- **Objective**: Implement standard custom domain exceptions (`AppException`, `NotFoundError`, `ConflictError`, `ValidationError`, `UnauthorizedError`, `ForbiddenError`, `RateLimitExceededError`) and centralized FastAPI exception handlers returning a uniform JSON envelope: `{"error": {"code": "...", "message": "...", "details": ...}}`.
- **Actions Taken**:
  - **Exception Hierarchy (`core/exceptions.py`)**:
    - Created `AppException` base class with `code`, `message`, `status_code`, `details`, and `headers`.
    - Created `NotFoundError` (HTTP 404, code `NOT_FOUND`).
    - Created `ConflictError` (HTTP 409, code `CONFLICT`).
    - Created `ValidationError` (HTTP 422, code `VALIDATION_ERROR`).
    - Created `UnauthorizedError` (HTTP 401, code `UNAUTHORIZED`).
    - Created `ForbiddenError` (HTTP 403, code `FORBIDDEN`).
    - Created `RateLimitExceededError` (HTTP 429, code `RATE_LIMIT_EXCEEDED`).
  - **Centralized Exception Handlers (`core/exceptions.py`, `main.py`)**:
    - `app_exception_handler`: Formats all `AppException` subclasses into `{"error": {"code": exc.code, "message": exc.message, ...}}`.
    - `http_exception_handler`: Intercepts `StarletteHTTPException` / `FastAPI HTTPException` and translates them into uniform `{ "error": { "code": ..., "message": ... } }` envelopes.
    - `validation_exception_handler`: Converts FastAPI/Pydantic `RequestValidationError` into uniform error envelopes with field-level details.
    - `generic_exception_handler`: Catches unhandled 500 exceptions, logs the traceback, and returns a clean `{ "error": { "code": "INTERNAL_SERVER_ERROR", "message": "An internal server error occurred." } }`.
    - `register_exception_handlers(app)`: Injected directly into `main.py` at application startup.
  - **Automated Test Suite (`tests/test_exceptions.py`)**:
    - Added 9 unit tests covering 404, 409, 422 (custom & Pydantic), 401, 403, 429 (with headers), standard HTTPException, and unhandled 500 error envelopes.

---

## 5. Test Suite & Validation Matrix

```powershell
.\.venv\Scripts\pytest tests/ -v
```

| Test File | Test Case | Description | Expected Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| `test_appointments_api.py` | `test_create_appointment_schedules_reminder` | Appointment create & Celery ETA reminder dispatch | Status 201, `send_reminder.apply_async(args=[id], eta=start-24h)` called | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_health_check` | Health check endpoint | Status 200, `db: true` | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_auth_signup_success` | Multi-tenant owner signup | Status 201, valid JWT, role `owner` | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_auth_signup_duplicate_email` | Duplicate email rejection | Status 400, "already exists" | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_auth_login_and_me` | User login and profile retrieval | Status 200, JWT token issued, profile returned | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_rbac_service_deletion_and_guard` | RBAC service deletion permission guard | Staff $\rightarrow$ **403 Forbidden**; Owner $\rightarrow$ **204 No Content** | ✅ PASSED |
| `test_exceptions.py` | `test_not_found_error_handler` | NotFoundError exception handling | Status 404, `code: NOT_FOUND` | ✅ PASSED |
| `test_exceptions.py` | `test_conflict_error_handler` | ConflictError exception handling | Status 409, `code: CONFLICT` | ✅ PASSED |
| `test_exceptions.py` | `test_validation_error_custom_handler` | ValidationError exception handling | Status 422, `code: VALIDATION_ERROR` | ✅ PASSED |
| `test_exceptions.py` | `test_unauthorized_error_handler` | UnauthorizedError exception handling | Status 401, `code: UNAUTHORIZED` | ✅ PASSED |
| `test_exceptions.py` | `test_forbidden_error_handler` | ForbiddenError exception handling | Status 403, `code: FORBIDDEN` | ✅ PASSED |
| `test_exceptions.py` | `test_rate_limit_exceeded_error_handler` | RateLimitExceededError exception handling | Status 429, `code: RATE_LIMIT_EXCEEDED` & Retry-After | ✅ PASSED |
| `test_exceptions.py` | `test_fastapi_http_exception_uniform_envelope` | Standard HTTPException conversion | Status 404, uniform error envelope | ✅ PASSED |
| `test_exceptions.py` | `test_pydantic_request_validation_error_handler` | Pydantic RequestValidationError conversion | Status 422, `code: VALIDATION_ERROR` & details list | ✅ PASSED |
| `test_exceptions.py` | `test_unhandled_crash_generic_handler` | Unhandled 500 error fallback | Status 500, `code: INTERNAL_SERVER_ERROR` | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_public_booking_success` | Public customer booking & client auto-creation | Status 201, client auto-created, Celery reminder scheduled | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_token_bucket_burst_rate_limiting` | Token bucket capacity exhaustion | Status 429, `Retry-After`, `X-RateLimit-*` headers | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_token_bucket_refills_mechanics` | Continuous token replenishment unit mechanics | Tokens replenish over time, allow after wait | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_multi_tenant_rate_limit_isolation` | Cross-tenant rate limit isolation | Tenant A rate-limited $\rightarrow$ Tenant B succeeds | ✅ PASSED |
| `test_reminders_task.py` | `test_celery_configuration` | Celery broker, JSON serializer & UTC timezone | Config matches JSON serializer & registered tasks | ✅ PASSED |
| `test_reminders_task.py` | `test_send_reminder_success` | Confirmed appointment reminder dispatch | Returns `status: "sent"`, populated message payload | ✅ PASSED |
| `test_reminders_task.py` | `test_send_reminder_cancelled_appointment` | Cancelled appointment reminder filter | Returns `status: "skipped"`, reason "cancelled" | ✅ PASSED |
| `test_reminders_task.py` | `test_send_reminder_non_existent` | Missing appointment ID handling | Returns `status: "skipped"`, reason "does not exist" | ✅ PASSED |
| `test_worker_resilience.py` | `test_celery_crash_resilience_configuration` | Celery late ACK & reject on worker lost config | `task_acks_late=True`, `task_reject_on_worker_lost=True` verified | ✅ PASSED |
| `test_worker_resilience.py` | `test_reminder_idempotency_deduplication` | Deduplication on double execution | 1st run: `sent`; 2nd run: `skipped (idempotency)` | ✅ PASSED |
| `test_worker_resilience.py` | `test_near_future_appointment_and_worker_resilience` | Worker mid-task crash and recovery simulation | Unacknowledged task completes on restart without loss | ✅ PASSED |

**Summary**: 26 passed in 235.12s. Full test suite passing 100% across authentication, appointments, RBAC guards, centralized exceptions and error envelopes, Celery reminders, Docker worker background service, worker crash resilience, and multi-tenant token-bucket rate limiting.



