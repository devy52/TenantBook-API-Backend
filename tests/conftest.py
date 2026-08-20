import asyncio
import concurrent.futures
import sys
from pathlib import Path
from typing import Any, Dict
import pytest
import redis
from sqlalchemy import select, delete, pool
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import settings
from models.tenant import Tenant
from models.user import User
from models.client import Client
from models.service import Service
from models.appointment import Appointment

# Protected slugs and domains that belong to the clean official seed dataset
PROTECTED_SLUGS = ["glow-salon", "zen-spa", "zenith-yoga"]
PROTECTED_EMAIL_DOMAINS = ("@glowsalon.com", "@zenspa.com", "@zenithyoga.com")


async def _async_cleanup_test_data():
    """
    Queries and purges all test-generated tenants, appointments, services,
    clients, and stray users from the database, leaving official seed data intact.
    """
    engine = create_async_engine(settings.DATABASE_URL, poolclass=pool.NullPool)
    session_factory = async_sessionmaker(
        bind=engine,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    try:
        async with session_factory() as session:
            # 1. Identify all non-seed test tenants
            stmt_tenants = select(Tenant.id).where(Tenant.slug.not_in(PROTECTED_SLUGS))
            res = await session.execute(stmt_tenants)
            test_tenant_ids = res.scalars().all()

            if test_tenant_ids:
                # Delete related records in reverse dependency order
                await session.execute(
                    delete(Appointment).where(Appointment.tenant_id.in_(test_tenant_ids))
                )
                await session.execute(
                    delete(Service).where(Service.tenant_id.in_(test_tenant_ids))
                )
                await session.execute(
                    delete(Client).where(Client.tenant_id.in_(test_tenant_ids))
                )
                await session.execute(
                    delete(User).where(User.tenant_id.in_(test_tenant_ids))
                )
                await session.execute(
                    delete(Tenant).where(Tenant.id.in_(test_tenant_ids))
                )
                await session.commit()

            # 2. Identify any stray test users not belonging to protected seed domains
            stmt_users = select(User.id, User.email)
            user_res = await session.execute(stmt_users)
            stray_user_ids = [
                row[0]
                for row in user_res.all()
                if not row[1].endswith(PROTECTED_EMAIL_DOMAINS)
            ]

            if stray_user_ids:
                await session.execute(delete(User).where(User.id.in_(stray_user_ids)))
                await session.commit()
    finally:
        await engine.dispose()


def _cleanup_redis_test_data():
    """
    Purges test keys (reminder idempotency locks, Celery results) from Redis
    after test execution to guarantee test isolation.
    """
    try:
        kwargs: Dict[str, Any] = {"socket_connect_timeout": 2}
        if settings.REDIS_URL.startswith("rediss://"):
            kwargs["ssl_cert_reqs"] = None
        r = redis.Redis.from_url(settings.REDIS_URL, **kwargs)
        keys_to_delete = (
            list(r.scan_iter("reminder:*"))
            + list(r.scan_iter("celery-task-meta-*"))
            + list(r.scan_iter("rate_limit:*"))
        )
        if keys_to_delete:
            r.delete(*keys_to_delete)
    except Exception:
        # Gracefully proceed if Redis is unreachable in disconnected environments
        pass


def run_cleanup_sync():
    """
    Safely executes the database and Redis cleanup routines from either
    synchronous test runners or active running asyncio event loops.
    """
    # 1. Purge Redis test keys
    _cleanup_redis_test_data()

    # 2. Purge PostgreSQL test records
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool_exec:
            future = pool_exec.submit(asyncio.run, _async_cleanup_test_data())
            return future.result()
    else:
        return asyncio.run(_async_cleanup_test_data())


@pytest.fixture(autouse=True)
def auto_cleanup_test_data():
    """
    Pytest autouse fixture: Runs after EVERY individual test to ensure
    all created test records are immediately purged from the database.
    """
    yield
    run_cleanup_sync()


def pytest_sessionfinish(session, exitstatus):
    """
    Pytest session finish hook: Ensures database is completely clean
    when the entire test run finishes.
    """
    run_cleanup_sync()
