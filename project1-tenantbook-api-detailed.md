# Project 1 — TenantBook API
### Multi-tenant booking backend — Python, FastAPI, Postgres, Celery

---

## Concepts Revised This Project
1. Layered architecture & dependency injection
2. Multi-tenancy patterns & Postgres Row-Level Security
3. Authentication vs. authorization, JWTs, OAuth2
4. Async task queues, message brokers, idempotency
5. Rate limiting, concurrency control, test coverage
6. Containerization & API documentation standards

---

## Overall System Architecture

```mermaid
graph TD
    Client[Client / Frontend]
    Auth[Supabase Auth<br/>JWT issuer]
    API[FastAPI App]
    Routers[Routers<br/>auth / tenants / services / appointments / webhooks]
    Deps[Auth + Tenant Dependencies<br/>verify JWT, SET LOCAL app.tenant_id]
    Services[Service Layer<br/>business logic]
    Repos[Repository Layer<br/>DB access only]
    DB[(Postgres<br/>RLS enabled)]
    Redis[(Redis)]
    Worker[Celery Worker]
    Provider[Webhook Provider]

    Client -->|Bearer JWT| API
    API --> Routers
    Routers --> Deps
    Deps -->|verifies against| Auth
    Deps --> Services
    Services --> Repos
    Repos -->|tenant-scoped queries| DB
    Services -->|apply_async| Redis
    Redis --> Worker
    Worker --> DB
    Provider -->|POST callback| Routers
```

**Why this shape**
- Four layers, each with exactly one job
- Routers: parse HTTP, call services
- Services: business rules, never touch SQL directly
- Repositories: only code that talks to the database
- DB: enforces tenant isolation independent of any layer above
- Payoff: each layer testable/changeable in isolation — swap Postgres later, only `repositories/` changes

---

## Day 1 — Scaffold

**Objective:** stand up a working, deployable skeleton — no business logic yet.

### Concept Revision

**1. Async I/O & ASGI**
- FastAPI is an ASGI app — async request/response cycle
- Route handlers are `await`-ed coroutines, not blocking calls
- One process holds thousands of idle connections cheaply (waiting on DB, external API, Celery result)
- Event loop switches to another coroutine instead of parking a thread
- Contrast: sync WSGI ties up a whole OS thread per blocked request

**2. Dependency Injection (`Depends()`)**
- A dependency function builds a resource once (DB session, config); the framework injects the result
- Makes auth/tenant logic pluggable — attach `Depends(get_current_user)` to a route
- Route body never needs to know *how* the user was authenticated, only that it will be
- This is what Day 2-3's auth/tenant logic plugs into

### Architecture

```mermaid
graph LR
    subgraph "docker-compose"
        api[api container]
        pg[(postgres-dev)]
        redis[(redis)]
    end
    api --> pg
    api --> redis
    dev[Your machine] -->|docker compose up| api
```

**Design decisions**
- Three containers, nothing tenant-aware yet
- Every later day builds *inside* this working, deployable skeleton
- Deployment isn't bolted on at the end — it's the starting shape

### Build Plan
| Block | Task |
|---|---|
| H1 | Python 3.12 venv. `pip install fastapi "uvicorn[standard]" "sqlalchemy[asyncio]" asyncpg alembic pydantic-settings python-jose passlib supabase celery redis pytest pytest-asyncio httpx`. Git init, `.gitignore`, folder structure (`app/api,core,models,schemas,repositories,services,tasks,tests`). |
| H2 | `core/config.py` — Pydantic `Settings` (DATABASE_URL, SUPABASE_URL, SUPABASE_KEY, REDIS_URL, SECRET_KEY, ENV). `core/database.py` — async engine, sessionmaker, `get_db()` dependency. |
| H3 | `main.py` — app instance, CORS middleware, empty routers (auth/tenants/services/appointments/webhooks), `/health` → `{"status":"ok","db":bool}`. |
| H4 | `docker-compose.yml` (api + postgres-dev + redis), multi-stage `Dockerfile`. Boot with `docker compose up`. |

### Checkpoint
- `curl localhost:8000/health` → 200
- `docker compose ps` shows 3 healthy containers

---

## Day 2 — Schema + Tenant Isolation

**Objective:** design the data model and make tenant isolation a database-enforced guarantee, not an app-level convention.

### Concept Revision

**1. Multi-tenancy patterns**
- **Database-per-tenant:** strongest isolation, most operational overhead (one migration = N migrations)
- **Schema-per-tenant:** middle ground, still awkward at scale
- **Shared schema + tenant_id column** *(what you're building)*: simplest to operate, but isolation depends on every query filtering correctly
- The one real risk of shared-schema: forget one `WHERE tenant_id = ...` and you leak data across customers

**2. Postgres Row-Level Security (RLS)**
- An RLS policy is an implicit `WHERE` clause Postgres attaches to *every* query on a table
- Evaluated against a session-local setting (`current_setting('app.tenant_id')`), not anything the app sends explicitly
- Once enabled, even a raw SQL query with a missing `WHERE` clause still can't return another tenant's rows
- This is "our database is incapable of leaking data," not "our code is careful" — the architectural centerpiece of this project

### Architecture

```mermaid
erDiagram
    TENANT ||--o{ USER : has
    TENANT ||--o{ CLIENT : has
    TENANT ||--o{ SERVICE : has
    TENANT ||--o{ APPOINTMENT : has
    SERVICE ||--o{ APPOINTMENT : booked_as
    CLIENT ||--o{ APPOINTMENT : books

    TENANT { uuid id PK  string name  string slug  string plan }
    USER { uuid id PK  uuid tenant_id FK  string email  string role }
    CLIENT { uuid id PK  uuid tenant_id FK  string name  string email }
    SERVICE { uuid id PK  uuid tenant_id FK  string name  int duration_min  numeric price }
    APPOINTMENT { uuid id PK  uuid tenant_id FK  uuid service_id FK  uuid client_id FK  timestamp start_at  timestamp end_at  string status }
```

```mermaid
sequenceDiagram
    participant R as Request
    participant Dep as DB Dependency
    participant PG as Postgres

    R->>Dep: incoming request, tenant_id=A
    Dep->>PG: BEGIN
    Dep->>PG: SET LOCAL app.tenant_id = 'A'
    R->>PG: SELECT * FROM appointments
    PG-->>R: only rows WHERE tenant_id = 'A' (RLS policy)
    Dep->>PG: COMMIT
```

**Design decisions**
- Every business table carries `tenant_id` + an RLS policy comparing it to the session setting
- The dependency sets that setting once per request, before any query runs
- The database — not the developer — guarantees isolation

### Build Plan
| Block | Task |
|---|---|
| H1 | SQLAlchemy models: `Tenant, User, Client, Service, Appointment` — UUID PKs, `tenant_id` FK on every business table, timestamp mixin. |
| H2 | `alembic init alembic`, async env.py config, `alembic revision --autogenerate -m "initial schema"` — review generated SQL by hand before applying. |
| H3 | RLS: `ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;` + `CREATE POLICY tenant_isolation ON appointments USING (tenant_id = current_setting('app.tenant_id')::uuid);` on every tenant table. DB dependency runs `SET LOCAL app.tenant_id = :id` per request. |
| H4 | `seed.py` — 2 tenants, 2 users each, sample services/appointments. Apply migration + seed. |

### Checkpoint
- With `app.tenant_id` set to tenant A in a raw psql session, `SELECT * FROM appointments` returns zero tenant-B rows — verify manually

---

## Day 3 — Auth

**Objective:** wire real authentication and role-based authorization.

### Concept Revision

**1. Authentication vs. authorization**
- Authentication answers "who is this"
- Authorization answers "what can they do"
- Kept architecturally distinct even though they sit in the same dependency chain

**2. JWT structure**
- Three base64 parts: header, payload, signature
- Signature = header+payload signed with a private key
- Anyone holding the public key (fetched from the issuer's JWKS endpoint) can verify it wasn't tampered with — no round-trip to the issuer needed
- This is what makes JWTs fast for stateless APIs — verification is pure cryptography, not a DB lookup

**3. OAuth2 authorization-code flow**
- Exists so your app never sees the user's Google password
- User authenticates with Google directly → Google redirects back with a short-lived code
- App (or Supabase, on your behalf) exchanges the code for tokens server-to-server

**4. Access/refresh token split**
- Short-lived access token → limits damage window if it leaks
- Longer-lived refresh token (used less often) → lets a session persist without re-entering a password every 15 minutes
- Same trust-minimization principle as the OAuth flow above

### Architecture

```mermaid
sequenceDiagram
    participant U as User
    participant FE as Frontend
    participant SB as Supabase Auth
    participant API as FastAPI
    participant Dep as get_current_user

    U->>FE: login (email/password or Google)
    FE->>SB: authenticate
    SB-->>FE: JWT (access + refresh)
    FE->>API: request + Authorization: Bearer JWT
    API->>Dep: verify_supabase_jwt(token)
    Dep->>SB: check against JWKS
    Dep-->>API: user_id, tenant_id, role
    API->>API: require_role("owner")?
    API-->>FE: 200 or 403
```

**Design decisions**
- JWT never carries `tenant_id`/`role` directly
- Dependency resolves the token's `sub` claim to your own `User` row — that row is the real source of truth
- A stale or compromised token still can't grant more access than your table currently allows

### Build Plan
| Block | Task |
|---|---|
| H1 | Supabase project: enable email/password + Google OAuth providers. |
| H2 | `core/security.py::verify_supabase_jwt(token)` — validates against Supabase JWKS, extracts `sub`, resolves to local `User`/`tenant_id`. |
| H3 | `api/deps.py::get_current_user`, `require_role("owner")` dependency factory. |
| H4 | `/auth/me`, `/auth/signup` (creates Supabase user + local User+Tenant transactionally). Role-guard on `DELETE /services/{id}`. |

### Checkpoint
- Pytest: staff token on the delete route → 403; owner token → 200

---

## Day 4 — Background Jobs

**Objective:** move slow/scheduled work off the request/response cycle.

### Concept Revision

**1. Producer-consumer pattern**
- API process (producer) doesn't run the reminder job — it drops a message on a queue (Redis, the broker) and returns immediately
- Worker process (consumer) picks messages off the queue whenever free, executes them
- Decoupling lets a slow/scheduled task never block an HTTP response
- Workers scale independently of API instances

**2. Idempotency**
- Message delivery is normally "at-least-once," not "exactly-once"
- A webhook provider that doesn't get a fast 200 *will* retry — meaning duplicate delivery is a certainty over enough traffic, not an edge case
- An idempotent handler checks "have I already processed this event id" before acting
- Same principle as idempotency keys in payment APIs — a foundational distributed-systems pattern

### Architecture

```mermaid
sequenceDiagram
    participant API as FastAPI
    participant Redis as Redis (broker)
    participant W as Celery Worker
    participant DB as Postgres
    participant P as Webhook Provider

    API->>DB: create appointment
    API->>Redis: apply_async(send_reminder, eta=start_at-24h)
    Note over Redis,W: eta reached
    Redis->>W: deliver task
    W->>P: send reminder
    P-->>API: POST /webhooks/delivery-status
    API->>DB: check processed_events (idempotency key)
    alt not yet processed
        API->>DB: update appointment.reminder_status
    else already processed
        API->>API: no-op, return 200
    end
```

**Design decisions**
- The `processed_events` table is small but critical
- Without it, a slow response from your own endpoint under load silently causes duplicate reminders

### Build Plan
| Block | Task |
|---|---|
| H1 | `tasks/celery_app.py` (broker=redis, json serializer), `tasks/reminders.py::send_reminder(appointment_id)`. |
| H2 | On appointment create, `send_reminder.apply_async(args=[id], eta=start_at - timedelta(hours=24))`. |
| H3 | `/webhooks/delivery-status` — HMAC signature check, `processed_events` table for idempotency (skip duplicate `webhook_event_id`). |
| H4 | Add `worker` service to docker-compose. Test: create near-future appointment, confirm task fires; kill worker mid-task, restart, confirm no duplicate/lost processing. |

### Checkpoint
- Worker-restart test passes
- Same webhook payload sent twice → single state change

---

## Day 5 — Hardening

**Objective:** make the API resilient to abuse and concurrent-access bugs.

### Concept Revision

**1. Rate limiting algorithms**
- **Fixed window** ("100 req/min"): simple, but allows a burst of 200 right at a window boundary
- **Sliding window**: avoids that, costs more to compute
- **Token bucket** *(what you're building)*: bucket refills at a steady rate, debited per request — allows short bursts while enforcing a long-run average
- The common industrial choice, and worth knowing *why*, not just how to implement it

**2. Concurrency control**
- A service-layer overlap check is correct in isolation but has a race condition: two requests can both pass the check before either commits → double-booking anyway
- Postgres `EXCLUDE USING gist` constraint closes that race window — enforced atomically by the DB's own transaction isolation
- Pattern: fast app-level check (good error messages) + slow-but-correct DB constraint (real guarantee) — generalizes to almost any invariant under concurrency

**3. Test coverage**
- Coverage % measures *lines executed*, not *behavior verified*
- 80% coverage with weak assertions is worse than 60% with tests that actually check isolation/overlap logic
- Write the isolation/overlap/idempotency tests first, let coverage land where it lands

### Architecture

```mermaid
flowchart TD
    Req[Incoming request] --> RL{Rate limit<br/>exceeded for tenant?}
    RL -->|yes| R429[429 Too Many Requests]
    RL -->|no| Val{Pydantic validation<br/>passes?}
    Val -->|no| R422[422 + field errors]
    Val -->|yes| Ov{Overlap check:<br/>existing appointment<br/>in this window?}
    Ov -->|yes| R409[409 Conflict]
    Ov -->|no| OK[Create appointment, 201]
```

### Build Plan
| Block | Task |
|---|---|
| H1 | Redis token-bucket rate limiter, keyed by `tenant_id`, applied to the public booking endpoint. |
| H2 | `core/exceptions.py` (NotFoundError, ConflictError, ValidationError) + centralized handlers returning `{"error":{"code","message"}}`. |
| H3 | Overlap-booking check in the service layer + Postgres `EXCLUDE USING gist` constraint as defense-in-depth. |
| H4 | `tests/` — isolation, auth, overlap, webhook-idempotency tests. `pytest --cov=app --cov-report=term-missing`, target ≥80% on `services/`. |

### Checkpoint
- Coverage report ≥80% on `services/`
- Full suite green

---

## Day 6 — Ship

**Objective:** give the architecture a public address.

### Concept Revision

**1. Multi-stage Docker builds**
- Solve one problem: build tools (compilers, dev deps) shouldn't end up in the production image
- Stage 1: build/install everything needed to produce the app
- Stage 2: copy only the finished artifact into a minimal base image
- Smaller images → faster deploys, smaller attack surface — standard practice, not optional

**2. OpenAPI as a contract**
- `/docs` isn't just documentation — it's a machine-readable contract
- Already proven its value: Project 2's Day 2 generated TypeScript types directly from it
- Treating `/docs` as a first-class deliverable is what makes that contract-first workflow possible

### Architecture

```mermaid
graph LR
    Repo[GitHub Repo] -->|deploy| Host[Railway / Fly.io]
    Host --> APIC[api container]
    Host --> PGManaged[(Managed Postgres<br/>or Supabase)]
    Host --> RedisManaged[(Managed Redis)]
    APIC -->|/health| Public[Public URL]
    APIC -->|/docs| Swagger[Swagger UI]
```

**Design decisions**
- Nothing new architecturally today — Days 1-5's design gets a public address
- A deployment problem (container only works with local `.env`, migration not applied to managed DB) signals a skipped step upstream, not a Day 6 problem

### Build Plan
| Block | Task |
|---|---|
| H1 | Production Dockerfile (non-root user, healthcheck), `docker-compose.prod.yml`. |
| H2 | Deploy to Railway/Fly.io, env vars set, verify `/health` on the public URL. |
| H3 | OpenAPI polish — tags, summaries, `response_model` examples on every route. |
| H4 | `README.md` — Mermaid architecture diagram, "why RLS not app-level filtering," setup steps, curl examples. |

### Checkpoint
- Live Swagger UI reachable
- A stranger can understand the tenancy design from the README in under 2 minutes
