from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import engine, get_db
from core.exceptions import register_exception_handlers
from schemas.common import HealthResponse, ErrorResponse


# ── Lifespan (startup / shutdown) ─────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Boot: soft-check DB connectivity. Shutdown: dispose connection pool."""
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        # Warn but don't crash — DB may not be up in local dev without Docker
        import logging
        logging.getLogger("uvicorn").warning(f"DB not reachable at startup: {exc}")
    yield
    await engine.dispose()


# ── OpenAPI Tags Metadata ─────────────────────────────────────────────────────
tags_metadata = [
    {
        "name": "health",
        "description": "Liveness and database reachability diagnostic health check.",
    },
    {
        "name": "auth",
        "description": "Tenant onboarding, user authentication, and JWT profile inspection.",
    },
    {
        "name": "services",
        "description": "Service catalog management with Role-Based Access Control (`OWNER`, `ADMIN`, `STAFF`).",
    },
    {
        "name": "appointments",
        "description": "Public customer booking (with token-bucket rate limiting) and authenticated appointment management.",
    },
    {
        "name": "webhooks",
        "description": "Idempotent external webhook handler with atomic Redis reservation locks (`webhook:idempotency:{tenant_id}:{event_id}`).",
    },
]


# ── App instance ──────────────────────────────────────────────────────────────
app = FastAPI(
    title="TenantBook Multi-Tenant Booking API",
    description="""
# 🚀 TenantBook API Documentation

TenantBook is a production-grade multi-tenant booking and appointment scheduling backend engine.

### 🌟 Key Architectural Capabilities
- **Multi-Tenant Isolation**: Strict logical tenant separation backed by PostgreSQL Row-Level Security (RLS) and foreign key constraints.
- **Two-Layer Double-Booking Defense**:
  - **Layer 1 (Application)**: Service-layer overlap detection via Allen's Interval Algebra.
  - **Layer 2 (Database Engine)**: PostgreSQL `EXCLUDE USING gist` exclusion constraint with `btree_gist`.
- **Token-Bucket Rate Limiting**: Distributed Redis token-bucket rate limiter defending public booking endpoints against burst abuse.
- **Idempotent Webhooks**: Redis atomic `SETNX` reservation preventing duplicate external state changes upon webhook retries.
- **Crash-Resilient Celery Workers**: Automated reminder dispatch with `task_acks_late=True` and worker lost rejection.
- **Centralized Error Hierarchy**: Uniform JSON error envelopes across all error conditions.
    """,
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    openapi_tags=tags_metadata,
    contact={
        "name": "TenantBook Engineering Team",
        "url": "https://github.com/example/tenant_book_backend",
        "email": "support@tenantbook.dev",
    },
    license_info={
        "name": "MIT",
        "url": "https://opensource.org/licenses/MIT",
    },
    lifespan=lifespan,
)

# ── Centralized Exception Handlers ────────────────────────────────────────────
register_exception_handlers(app)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.ENV == "development" else [],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Health check ──────────────────────────────────────────────────────────────
@app.get(
    "/health",
    tags=["health"],
    summary="System Health and Liveness Probe",
    description="Checks API service liveness and verifies connectivity to the primary PostgreSQL database.",
    response_model=HealthResponse,
    responses={
        200: {"description": "Service is healthy and reachable", "model": HealthResponse},
        500: {"description": "Internal server error or database unreachable", "model": ErrorResponse},
    },
)
async def health(db: AsyncSession = Depends(get_db)):
    """Returns service liveness + DB reachability."""
    db_ok = False
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        pass
    return {"status": "ok", "db": db_ok, "version": "1.0.0"}


# ── Routers ───────────────────────────────────────────────────────────────────
from app.api import api_router

app.include_router(api_router)
