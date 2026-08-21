# TenantBook Engineering Logs & Changelog

## 1. Project Overview & Architecture
TenantBook is a multi-tenant SaaS booking and scheduling engine built with FastAPI, PostgreSQL (asyncpg + SQLAlchemy 2.0), Redis, and Celery.

### Core Modules
- **`app/api/auth.py`**: Authentication endpoints (signup, login, me) with JWT tokens and bcrypt password hashing. (100% test coverage)
- **`app/api/services.py`**: Service catalog CRUD operations with role-based access control (`OWNER`, `ADMIN`, `STAFF`). (100% test coverage)
- **`app/api/appointments.py`**: Appointment management, public booking with token-bucket rate limiter, service-layer overlap prevention, and Celery reminder dispatch. (100% test coverage)
- **`app/api/deps.py`**: Dependency injection, RBAC role enforcement, and JWT user resolution. (100% test coverage)
- **`app/api/webhooks.py`**: Idempotent incoming webhook processing with atomic Redis reservation locks (`webhook:idempotency:{tenant_id}:{event_id}`). (100% test coverage)
- **`core/rate_limiter.py`**: Atomic Redis-backed token bucket rate limiter (`check_rate_limit(tenant_id)`).
- **`core/exceptions.py`**: Centralized domain exception hierarchy (`AppException`, `NotFoundError`, `ConflictError`, `ValidationError`, `UnauthorizedError`, `ForbiddenError`, `RateLimitExceededError`) and FastAPI exception handlers returning uniform error envelopes.
- **`tasks/reminders.py`**: Celery reminder task with crash resilience (`task_acks_late=True`, `task_reject_on_worker_lost=True`), idempotency deduplication (`reminder:sent:<id>`), and lifecycle status filtering.

---

## 2. Phase-by-Phase Changelog

### Phase 1–8: Foundation, Authentication, Celery Reminders & Worker Crash Resilience
- Multi-tenant data model with `Tenant`, `User`, `Client`, `Service`, and `Appointment`.
- JWT authentication and role-based permissions (`OWNER` vs `STAFF`).
- Scheduled reminder tasks (ETA 24 hours prior to appointment).
- Celery crash resilience with late ACK, unacknowledged task redispatch upon worker termination, and Redis idempotency locks.

### Phase 9: Redis Token-Bucket Rate Limiter on Public Booking
- Implemented `TokenBucketRateLimiter` in `core/rate_limiter.py` using atomic Redis pipelines.
- Applied rate limiter keyed by `tenant_id` to `POST /appointments/public`.
- Rate limiting tests verifying capacity bursts, continuous refill, and cross-tenant budget isolation.
- Automatic Redis test data cleanup in `tests/conftest.py`.

### Phase 10: Centralized Exception Hierarchy & Uniform Error Handlers
- Created `core/exceptions.py` with custom domain exceptions:
  - `AppException` (base)
  - `NotFoundError` (404)
  - `ConflictError` (409)
  - `ValidationError` (422)
  - `UnauthorizedError` (401)
  - `ForbiddenError` (403)
  - `RateLimitExceededError` (429)
- Built centralized FastAPI exception handlers returning uniform `{"error": {"code": "...", "message": "...", "details": ...}}` JSON envelopes.
- Integrated exception handlers into `main.py` via `register_exception_handlers(app)`.
- 9 dedicated unit tests in `tests/test_exceptions.py`.

### Phase 11: Double-Booking Overlap Prevention (Service Layer + Postgres GiST Exclusion Constraint)
- **Objective**: Prevent staff double-booking using a two-layer defense-in-depth strategy: application-level overlap checking and PostgreSQL `EXCLUDE USING gist` constraint on Supabase / PostgreSQL.
- **Actions Taken**:
  - **Alembic Migration (`alembic/versions/0bc5a1a9e914_add_gist_no_overlap_constraint.py`)**:
    - Enabled `btree_gist` PostgreSQL extension (`CREATE EXTENSION IF NOT EXISTS btree_gist;`).
    - Added GiST exclusion constraint on `appointments`:
      ```sql
      ALTER TABLE appointments
      ADD CONSTRAINT no_overlapping_staff_appointments
      EXCLUDE USING gist (
          tenant_id WITH =,
          user_id WITH =,
          tstzrange(start_time, end_time, '[)') WITH &&
      )
      WHERE (status NOT IN ('CANCELLED', 'RESCHEDULED'));
      ```
    - Applied migration cleanly via `alembic upgrade head`.
  - **Service Layer Overlap Pre-Check (`app/api/appointments.py`)**:
    - Created `check_staff_overlap(db, tenant_id, user_id, start_time, end_time, exclude_appointment_id)` using Allen's Interval Algebra:
      `Appointment.start_time < end_time AND Appointment.end_time > start_time`
    - Applied overlap check to `POST /appointments/public`, `POST /appointments`, and `PUT /appointments/{id}`.
    - Added database `IntegrityError` safety catches translating race-condition constraint triggers to `ConflictError` (HTTP 409).

### Phase 12: Comprehensive Multi-Tenant Isolation, Webhook Idempotency & 100% Statement Code Coverage
- **Objective**: Achieve 100% statement coverage across `app/api/appointments.py`, `app/api/auth.py`, `app/api/deps.py`, `app/api/services.py`, and `app/api/webhooks.py` with zero regressions on existing business logic.
- **Actions Taken**:
  - **Webhook Idempotency (`app/api/webhooks.py`, `schemas/webhook.py`, `tests/test_webhooks.py`)**:
    - Atomic Redis key reservation (`webhook:idempotency:{tenant_id}:{event_id}`).
    - Event transitions (`appointment.payment_succeeded` $\rightarrow$ `CONFIRMED`, `appointment.cancelled` $\rightarrow$ `CANCELLED`, `appointment.completed` $\rightarrow$ `COMPLETED`).
    - Duplicate payload deduplication with single state change preserved.
  - **Multi-Tenant Isolation Tests (`tests/test_isolation.py`)**:
    - Cross-tenant service access rejection (GET/PUT/DELETE return 404).
    - Cross-tenant appointment access rejection (GET/PUT/DELETE return 404).
    - Multi-tenant listing isolation and cross-tenant booking protection.
  - **Appointments Full Coverage (`tests/test_appointments_full_coverage.py`)**:
    - Inverted time interval validation (`start_time >= end_time` $\rightarrow$ 422).
    - Missing resource 404s for tenant, service, staff, and client.
    - Existing client re-booking auto-update flow.
    - Query status filtering (`?status=confirmed`).
    - Detail relationship eager-loading (`client`, `service`, `user`).
    - Appointment deletion (204 No Content).
    - Database `IntegrityError` defense-in-depth and generic fallback error translation.
  - **Auth, Deps & Webhooks Misc Coverage (`tests/test_misc_coverage.py`, `tests/test_auth_isolation.py`)**:
    - Duplicate tenant name rejection (400) and slug collision suffixing.
    - Non-numeric token `sub` fallback.
    - Supabase Auth creation mocked failure branches.
    - Webhook 500 error handling and idempotency lock cleanup.

### Phase 13: Production Hardening, Cloud Deployment Manifests & OpenAPI Polish (Day 6 — Ship)
- **Objective**: Complete Day 6 productionization tasks (H1, H2, H3, H4) from `project1-tenantbook-api-detailed.md`.
- **Actions Taken**:
  - **H1 — Production Containerization**:
    - Built hardened multi-stage [`deploy/Dockerfile.prod`](deploy/Dockerfile.prod) with non-root user `appuser:appgroup` (UID/GID 1001) and Docker `HEALTHCHECK` probe.
    - Created [`deploy/docker-compose.prod.yml`](deploy/docker-compose.prod.yml) orchestrating `api`, `worker`, `postgres`, and `redis` with persistent named volumes and healthcheck dependencies.
    - Created [`deploy/entrypoint.sh`](deploy/entrypoint.sh) for automatic Alembic migrations before starting web services.
  - **H2 — Cloud Deployment Configurations**:
    - Created [`deploy/fly.toml`](deploy/fly.toml) configured with `/health` checks, auto-start/stop machines, and concurrency limits.
    - Created [`deploy/railway.json`](deploy/railway.json) and [`deploy/Procfile`](deploy/Procfile) defining release, web, and Celery worker processes.
    - Created [`.env.example`](.env.example) documenting all required application, database, Redis, rate limiting, and JWT environment variables.
    - Created [`deploy/README.md`](deploy/README.md) documenting production stack usage and CLI commands.
  - **H3 — OpenAPI Polish**:
    - Enriched [`main.py`](main.py) with comprehensive OpenAPI description, contact details, MIT license, and semantic `openapi_tags`.
    - Created [`schemas/common.py`](schemas/common.py) containing `HealthResponse` and standard `ErrorResponse` envelopes.
    - Added explicit `responses` status code mappings (200, 201, 204, 400, 401, 403, 404, 409, 422, 429, 500) across all route handlers in `auth.py`, `services.py`, `appointments.py`, and `webhooks.py`.
    - Enriched all Pydantic models in `schemas/` with `Field(..., examples=[...], description="...")` and `json_schema_extra` payloads.
  - **H4 — Production README**:
    - Authored comprehensive [`README.md`](README.md) featuring:
      - Mermaid overall system architecture diagram
      - Mermaid request lifecycle & concurrency / rate-limiting diagram
      - Deep dive: *"Why Database-Level Enforcement (Postgres GiST & RLS) over Application-Level Filtering"*
      - Quickstart guides for Docker Compose and native virtual environment
      - Deployment guides for Fly.io, Railway, and Docker Production
      - Complete copy-paste `curl` examples for every API workflow.

### Phase 14: Monorepo Directory Restructuring (`tenant_book_backend` & `tenant_book_frontend`)
- **Objective**: Organize workspace into separate `tenant_book_backend` and `tenant_book_frontend` directories.
- **Actions Taken**:
  - Rebuilt and repaired Python virtual environment (`.venv`) inside `tenant_book_backend` to fix hardcoded absolute binary paths in Windows launcher scripts.
  - Reinstalled full dependency matrix (`requirements.txt`).
  - Added root-level `.vscode/settings.json` configuring Python interpreter and analysis paths for multi-folder project root.
  - Re-verified all 52 tests (52/52 passing with 100% statement coverage on all 400 statements).

### Phase 15: Render Blueprint Deployment Specification
- **Objective**: Support native Render Infrastructure-as-Code deployment.
- **Actions Taken**:
  - Created [`render.yaml`](render.yaml) and [`deploy/render.yaml`](deploy/render.yaml) multi-service Blueprint configuring both `tenantbook-api` Web Service and `tenantbook-celery-worker` Background Worker.
  - Configured Docker build context `.`, Dockerfile path `deploy/Dockerfile.prod`, and health check path `/health`.
  - Updated [`deploy/README.md`](deploy/README.md) and master [`README.md`](README.md) with Render deployment walkthroughs.

---

## 3. Test Suite & Coverage Report

```powershell
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing
```

### Coverage Results (100% Across All Application Modules):
```
Name                      Stmts   Miss  Cover   Missing
-------------------------------------------------------
app\__init__.py               0      0   100%
app\api\__init__.py          14      0   100%
app\api\appointments.py     161      0   100%   <-- 100% Covered
app\api\auth.py              75      0   100%   <-- 100% Covered
app\api\deps.py              47      0   100%   <-- 100% Covered
app\api\services.py          55      0   100%   <-- 100% Covered
app\api\webhooks.py          48      0   100%   <-- 100% Covered
-------------------------------------------------------
TOTAL                       400      0   100%   <-- 100% TOTAL COVERAGE
```

### Full Test Matrix (52 / 52 Passed):

| Test File | Test Case | Description | Expected Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| `test_appointments_api.py` | `test_create_appointment_schedules_reminder` | Appointment create & Celery ETA reminder dispatch | Status 201, `send_reminder.apply_async` called | ✅ PASSED |
| `test_appointments_full_coverage.py` | `test_check_staff_overlap_inverted_times` | Inverted appointment time bounds ($start \ge end$) | Raises `ValidationError` (422) | ✅ PASSED |
| `test_appointments_full_coverage.py` | `test_public_booking_missing_resources_and_client_update` | Public booking missing tenant/service/staff 404s & client update | Status 404s for invalid resources; 201 for client update | ✅ PASSED |
| `test_appointments_full_coverage.py` | `test_authenticated_booking_missing_resources_and_integrity_error` | Authenticated booking missing client/staff 404s | Status 404s for invalid resources | ✅ PASSED |
| `test_appointments_full_coverage.py` | `test_appointments_query_filters_get_by_id_and_delete` | Status query filter, eager-loaded detail GET, and DELETE | 200 with loaded relations; 204 on delete | ✅ PASSED |
| `test_appointments_full_coverage.py` | `test_appointments_integrity_error_handlers` | Overlap vs generic `IntegrityError` database handling | 409 for overlap conflict; 500 for generic DB error | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_health_check` | Health check endpoint | Status 200, `db: true` | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_auth_signup_success` | Multi-tenant owner signup | Status 201, valid JWT, role `owner` | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_auth_signup_duplicate_email` | Duplicate email rejection | Status 400, "already exists" | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_auth_login_and_me` | User login and profile retrieval | Status 200, JWT token issued | ✅ PASSED |
| `test_auth_and_rbac.py` | `test_rbac_service_deletion_and_guard` | RBAC service deletion permission guard | Staff $\rightarrow$ **403 Forbidden**; Owner $\rightarrow$ **204 No Content** | ✅ PASSED |
| `test_auth_isolation.py` | `test_auth_login_failures` | Login with bad password, non-existent user, deactivated user | Status 401 Unauthorized across all attempts | ✅ PASSED |
| `test_auth_isolation.py` | `test_auth_token_edge_cases` | Expired tokens, invalid signature, missing claims, deleted user | Status 401 Unauthorized across all token edge cases | ✅ PASSED |
| `test_exceptions.py` | `test_not_found_error_handler` | NotFoundError exception handling | Status 404, `code: NOT_FOUND` | ✅ PASSED |
| `test_exceptions.py` | `test_conflict_error_handler` | ConflictError exception handling | Status 409, `code: CONFLICT` | ✅ PASSED |
| `test_exceptions.py` | `test_validation_error_custom_handler` | ValidationError exception handling | Status 422, `code: VALIDATION_ERROR` | ✅ PASSED |
| `test_exceptions.py` | `test_unauthorized_error_handler` | UnauthorizedError exception handling | Status 401, `code: UNAUTHORIZED` | ✅ PASSED |
| `test_exceptions.py` | `test_forbidden_error_handler` | ForbiddenError exception handling | Status 403, `code: FORBIDDEN` | ✅ PASSED |
| `test_exceptions.py` | `test_rate_limit_exceeded_error_handler` | RateLimitExceededError exception handling | Status 429, `code: RATE_LIMIT_EXCEEDED` & Retry-After | ✅ PASSED |
| `test_exceptions.py` | `test_fastapi_http_exception_uniform_envelope` | Standard HTTPException conversion | Status 404, uniform error envelope | ✅ PASSED |
| `test_exceptions.py` | `test_pydantic_request_validation_error_handler` | Pydantic RequestValidationError conversion | Status 422, `code: VALIDATION_ERROR` | ✅ PASSED |
| `test_exceptions.py` | `test_unhandled_crash_generic_handler` | Unhandled 500 error fallback | Status 500, `code: INTERNAL_SERVER_ERROR` | ✅ PASSED |
| `test_isolation.py` | `test_service_multi_tenant_isolation` | Cross-tenant service isolation (GET/PUT/DELETE) | Returns 404 Not Found for cross-tenant attempts | ✅ PASSED |
| `test_isolation.py` | `test_appointment_multi_tenant_isolation` | Cross-tenant appointment isolation (GET/PUT/DELETE) | Returns 404 Not Found for cross-tenant attempts | ✅ PASSED |
| `test_isolation.py` | `test_cross_tenant_resource_booking_rejected` | Cross-tenant service/staff booking attempt | Returns 404 Not Found | ✅ PASSED |
| `test_misc_coverage.py` | `test_auth_duplicate_tenant_name_and_slug_collision` | Duplicate tenant organization name and auto-suffixing slug | 400 for duplicate tenant name; random suffix for slug | ✅ PASSED |
| `test_misc_coverage.py` | `test_create_supabase_user_branches` | Supabase auth creation fallback and exception branches | Returns None on missing URL or error; returns ID on success | ✅ PASSED |
| `test_misc_coverage.py` | `test_deps_non_numeric_sub_fallback` | JWT token with non-numeric sub claim | Returns 401 Unauthorized | ✅ PASSED |
| `test_misc_coverage.py` | `test_webhook_unhandled_exception_handling` | Webhook execution runtime crash handling | Returns 500 Internal Server Error & lock cleaned up | ✅ PASSED |
| `test_overlap_booking.py` | `test_service_layer_overlap_rejected_authenticated` | Overlapping booking rejected (authenticated) | Status 409, `CONFLICT` | ✅ PASSED |
| `test_overlap_booking.py` | `test_service_layer_overlap_rejected_public_booking` | Overlapping booking rejected (public booking) | Status 409, `CONFLICT` | ✅ PASSED |
| `test_overlap_booking.py` | `test_adjacent_back_to_back_bookings_allowed` | Adjacent back-to-back booking `[10-11]` and `[11-12]` | Status 201, both booked | ✅ PASSED |
| `test_overlap_booking.py` | `test_cancelled_appointment_does_not_block_slot` | Slot freed upon appointment cancellation | Status 201, re-booked | ✅ PASSED |
| `test_overlap_booking.py` | `test_different_staff_same_time_slot_allowed` | Concurrent slot for different staff members | Status 201, both booked | ✅ PASSED |
| `test_overlap_booking.py` | `test_update_appointment_overlap_and_self_update` | Rescheduling collisions vs self-updates | Self $\rightarrow$ 200; Collision $\rightarrow$ 409 | ✅ PASSED |
| `test_overlap_booking.py` | `test_postgres_gist_exclusion_constraint_defense_in_depth` | Direct DB insert caught by Postgres GiST constraint | `IntegrityError` from GiST constraint | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_public_booking_success` | Public customer booking & client auto-creation | Status 201, client created | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_token_bucket_burst_rate_limiting` | Token bucket capacity exhaustion | Status 429, `Retry-After` headers | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_token_bucket_refills_mechanics` | Continuous token replenishment unit mechanics | Replenishes over time | ✅ PASSED |
| `test_public_booking_rate_limit.py` | `test_multi_tenant_rate_limit_isolation` | Cross-tenant rate limit isolation | Tenant A rate-limited $\rightarrow$ Tenant B succeeds | ✅ PASSED |
| `test_reminders_task.py` | `test_celery_configuration` | Celery broker, JSON serializer & UTC timezone | Registered tasks verified | ✅ PASSED |
| `test_reminders_task.py` | `test_send_reminder_success` | Confirmed appointment reminder dispatch | Returns `status: "sent"` | ✅ PASSED |
| `test_reminders_task.py` | `test_send_reminder_cancelled_appointment` | Cancelled appointment reminder filter | Returns `status: "skipped"` | ✅ PASSED |
| `test_reminders_task.py` | `test_send_reminder_non_existent` | Missing appointment ID handling | Returns `status: "skipped"` | ✅ PASSED |
| `test_services_coverage.py` | `test_services_crud_full_lifecycle` | Complete CRUD, RBAC guards, and error paths | 100% statements covered in `app/api/services.py` | ✅ PASSED |
| `test_webhooks.py` | `test_webhook_payment_succeeded_and_idempotency` | Payment success state transition & idempotent duplicate delivery | 1st: `processed` (confirmed); 2nd: `duplicate` (single state change) | ✅ PASSED |
| `test_webhooks.py` | `test_webhook_cancelled_event` | Webhook event `appointment.cancelled` | Transitions appointment to `CANCELLED` | ✅ PASSED |
| `test_webhooks.py` | `test_webhook_completed_event` | Webhook event `appointment.completed` | Transitions appointment to `COMPLETED` | ✅ PASSED |
| `test_webhooks.py` | `test_webhook_non_existent_appointment_handled_gracefully` | Webhook for non-existent appointment ID | Processed gracefully without exception | ✅ PASSED |
| `test_worker_resilience.py` | `test_celery_crash_resilience_configuration` | Celery late ACK & reject on worker lost config | `task_acks_late=True` verified | ✅ PASSED |
| `test_worker_resilience.py` | `test_reminder_idempotency_deduplication` | Deduplication on double execution | 1st: `sent`; 2nd: `skipped` | ✅ PASSED |
| `test_worker_resilience.py` | `test_near_future_appointment_and_worker_resilience` | Full near-future appointment lifecycle | Confirmed & scheduled | ✅ PASSED |
