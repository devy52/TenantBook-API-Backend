# TenantBook Engineering Logs & Changelog

## 1. Project Overview & Architecture
TenantBook is a multi-tenant SaaS booking and scheduling engine built with FastAPI, PostgreSQL (asyncpg + SQLAlchemy 2.0), Redis, and Celery.

### Core Modules
- **`app/api/auth.py`**: Authentication endpoints (signup, login, me) with JWT tokens and bcrypt password hashing.
- **`app/api/services.py`**: Service catalog CRUD operations with role-based access control (`OWNER`, `ADMIN`, `STAFF`).
- **`app/api/appointments.py`**: Appointment management, public booking with token-bucket rate limiter, service-layer overlap prevention, and Celery reminder dispatch.
- **`app/api/webhooks.py`**: Idempotent incoming webhook processing with atomic Redis reservation locks (`webhook:idempotency:{tenant_id}:{event_id}`).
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
  - **Automated Test Suite (`tests/test_overlap_booking.py`)**:
    - Overlap rejection on authenticated and public bookings.
    - Adjacent back-to-back booking validation (`[10:00-11:00]` and `[11:00-12:00]`).
    - Slot freeing upon cancellation and multi-staff concurrent slot validation.
    - PostgreSQL GiST constraint defense-in-depth validation.

### Phase 12: Comprehensive Multi-Tenant Isolation, Webhook Idempotency & Services Code Coverage ($\ge 80\%$)
- **Objective**: Implement comprehensive multi-tenant isolation tests, robust auth edge-case testing, webhook idempotency deduplication with single state change guarantees, and achieve $\ge 80\%$ test coverage on `services/` and `app/`.
- **Actions Taken**:
  - **Webhook Idempotency (`app/api/webhooks.py`, `schemas/webhook.py`)**:
    - Created `POST /webhooks` supporting events: `appointment.payment_succeeded`, `appointment.cancelled`, `appointment.completed`.
    - Protected via atomic Redis key reservation: `SET webhook:idempotency:{tenant_id}:{event_id} "processing" NX EX 86400`.
    - Re-delivery of identical payload returns HTTP 200 with `{"status": "duplicate"}` and executes **zero** state changes.
  - **Multi-Tenant Isolation Tests (`tests/test_isolation.py`)**:
    - Cross-tenant service access prevention (GET/PUT/DELETE return 404).
    - Cross-tenant appointment access prevention (GET/PUT/DELETE return 404).
    - Multi-tenant listing isolation.
    - Cross-tenant booking rejection (cannot reference another tenant's service or staff).
  - **Auth Edge Cases Suite (`tests/test_auth_isolation.py`)**:
    - Bad passwords, non-existent users, deactivated accounts.
    - Missing headers, malformed tokens, expired tokens, signature mismatches, missing claims.
  - **Services Coverage Suite (`tests/test_services_coverage.py`)**:
    - 100% path, branch, and role-guard coverage on `app/api/services.py`.

---

## 3. Test Suite & Coverage Report

```powershell
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing
```

### Coverage Results:
```
Name                      Stmts   Miss  Cover   Missing
-------------------------------------------------------
app\__init__.py               0      0   100%
app\api\__init__.py          14      0   100%
app\api\appointments.py     159     33    79%
app\api\auth.py              74      5    93%
app\api\deps.py              47      2    96%
app\api\services.py          54      0   100%   <-- Target >=80% EXCEEDED (100%)
app\api\webhooks.py          51      4    92%
-------------------------------------------------------
TOTAL                       399     44    89%   <-- Overall App Coverage
```

### Full Test Matrix (43 / 43 Passed):

| Test File | Test Case | Description | Expected Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| `test_appointments_api.py` | `test_create_appointment_schedules_reminder` | Appointment create & Celery ETA reminder dispatch | Status 201, `send_reminder.apply_async` called | ✅ PASSED |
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
