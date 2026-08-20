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

---

## 3. Deep-Dive File Modification Records

### `core/security.py`
- **Initial State**: Contained placeholder `pwd_context = CryptContext(schemes=["bcrypt"])` and local `create_access_token` / `decode_access_token`.
- **Modifications**:
  - Removed `passlib` due to Python 3.12+ `bcrypt.__about__` deprecation.
  - Added direct `bcrypt.hashpw` and `bcrypt.checkpw` helpers with 72-byte truncation safety.
  - Added in-memory JWKS cache: `_jwks_cache = {"keys": [], "fetched_at": 0}` with 600s TTL.
  - Added `_fetch_supabase_jwks()`: uses `httpx.Client(timeout=5.0)` to fetch `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`.
  - Added `verify_supabase_jwt(token: str) -> dict[str, Any]`: handles Bearer prefix trimming, header inspection (`kid`), JWK decoding, and fallback to `settings.SECRET_KEY`.

### `app/api/deps.py` & `api/deps.py`
- **Purpose**: Central dependency injection module for request-level authentication and authorization.
- **Key Functions**:
  - `get_current_user(credentials: Optional[HTTPAuthorizationCredentials], db: AsyncSession)`:
    1. Validates presence of Bearer credentials (returns `401 Unauthorized` if missing).
    2. Validates token via `verify_supabase_jwt`.
    3. Queries `User` by `email` (primary) or `id` (fallback).
    4. Validates `user.is_active` (returns `401 Unauthorized` if disabled).
    5. Returns active `User` instance.
  - `require_role(*allowed_roles: Union[str, UserRole])`:
    1. Normalizes allowed roles into a lowercase set.
    2. Compares `current_user.role` against allowed roles.
    3. Raises `403 Forbidden` (`Operation not permitted: insufficient privileges`) if user lacks permission.

### `schemas/user.py` & `schemas/__init__.py`
- **Modifications**:
  - Added `UserSignUp(BaseModel)` with fields: `email`, `password` (min 8 chars), `full_name`, `tenant_name`, and optional regex-validated `tenant_slug`.
  - Added `SignUpResponse(BaseModel)` containing `user: UserResponse`, `tenant: TenantResponse`, `access_token: str`, and `token_type: str`.
  - Exported schemas in `schemas/__init__.py`.

### `app/api/auth.py`
- **Endpoints**:
  - `POST /auth/signup` (201 Created): Uniqueness checks on email and slug $\rightarrow$ optional Supabase Auth signup $\rightarrow$ atomic local `Tenant` + `User(role=owner)` creation $\rightarrow$ issues JWT $\rightarrow$ returns `SignUpResponse`.
  - `POST /auth/login` (200 OK): Validates email & bcrypt hash $\rightarrow$ updates `last_login_at` $\rightarrow$ returns `Token(access_token, token_type="bearer")`.
  - `GET /auth/me` (200 OK): Injects `current_user: User = Depends(get_current_user)` and returns profile.

### `app/api/services.py`
- **Endpoints**:
  - `GET /services`: Filters services by `Service.tenant_id == current_user.tenant_id`.
  - `POST /services`: Injects `require_role("owner", "admin")` to create a service.
  - `GET /services/{id}`: Returns single service if matching `tenant_id` (404 otherwise).
  - `PUT /services/{id}`: Updates service fields (requires `owner` or `admin`).
  - `DELETE /services/{id}`: Injects `require_role(UserRole.OWNER)`. Deletes service if owned by current tenant; returns 403 for staff, 404 if not found, 204 No Content on success.

### `app/api/__init__.py`
- **Modifications**:
  - Structured `app/api/__init__.py` to consolidate all sub-routers (`auth_router`, `services_router`, `tenants_router`, `appointments_router`, `webhooks_router`) into a single master `api_router`.
  - Re-exported core dependencies (`get_current_user`, `require_role`, `security`).
  - Removed duplicate root `api/` directory in favor of standardizing solely on `app/api/`.

### `main.py`
- **Modifications**:
  - Replaced manual router imports and stub mounts with a single clean inclusion: `app.include_router(api_router)`.



### `tests/test_auth_and_rbac.py`
- **Modifications**:
  - Configured `test_engine` with `poolclass=pool.NullPool` to prevent connection leaks across event loops.
  - Overrode `get_db` dependency with `TestSessionLocal`.
  - Implemented 5 end-to-end async tests.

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
  In `tests/test_auth_and_rbac.py`, configured a test engine with `pool.NullPool` and overrode `app.dependency_overrides[get_db]`.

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

### Database Maintenance: Test Data Cleanup Script (`test1.py`)
- **Action**: Created async database maintenance script in `test1.py` to identify and cascade-delete all test-generated tenants, accounts, and stray records, verifying a clean demo state.
- **Result**: Successfully pruned 31+ test tenants and restored clean demo state containing only official seed data (Glow Hair Salon & Zen Wellness Spa).

---



## 5. Test Suite & Validation Matrix

```powershell
.\.venv\Scripts\pytest tests/test_auth_and_rbac.py -v
```

| Test Case | Method & Endpoint | Expected Result | Status |
| :--- | :--- | :--- | :--- |
| `test_health_check` | `GET /health` | Status 200, `db: true` | ✅ PASSED |
| `test_auth_signup_success` | `POST /auth/signup` | Status 201, valid JWT, role `owner` | ✅ PASSED |
| `test_auth_signup_duplicate_email` | `POST /auth/signup` | Status 400, "already exists" | ✅ PASSED |
| `test_auth_login_and_me` | `POST /auth/login` & `GET /auth/me` | Status 200, JWT token issued, profile returned | ✅ PASSED |
| `test_rbac_service_deletion_and_guard` | `DELETE /services/{id}` | Staff $\rightarrow$ **403 Forbidden**; Owner $\rightarrow$ **204 No Content** | ✅ PASSED |

**Summary**: 5 passed in 40.20s. Schema integrity, tenant isolation, and RBAC guards verified.
