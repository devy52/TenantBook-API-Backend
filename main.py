from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


from core.config import settings
from core.database import engine, get_db
from core.exceptions import register_exception_handlers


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


# ── App instance ──────────────────────────────────────────────────────────────
app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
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
@app.get("/health", tags=["health"])
async def health(db: AsyncSession = Depends(get_db)):
    """Returns service liveness + DB reachability."""
    db_ok = False
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        pass
    return {"status": "ok", "db": db_ok}


# ── Routers ───────────────────────────────────────────────────────────────────
from app.api import api_router

app.include_router(api_router)


