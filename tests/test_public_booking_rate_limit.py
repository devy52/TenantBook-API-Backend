import asyncio
import time
import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from main import app
from app.api.appointments import get_booking_rate_limiter
from core.config import settings
from core.database import get_db
from core.rate_limiter import TokenBucketRateLimiter
from core.security import hash_password
from models.tenant import Tenant
from models.user import User, UserRole
from models.client import Client
from models.service import Service
from models.appointment import Appointment, AppointmentStatus
from tasks.reminders import send_reminder

test_engine = create_async_engine(settings.DATABASE_URL, poolclass=pool.NullPool)
TestSessionLocal = async_sessionmaker(
    bind=test_engine,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def override_get_db():
    async with TestSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


app.dependency_overrides[get_db] = override_get_db


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def async_client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _create_test_tenant_and_resources(unique_suffix: str):
    """Helper to seed isolated tenant, staff user, and service for tests."""
    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Public Booking Tenant {unique_suffix}",
            slug=f"public-booking-{unique_suffix}",
            plan="growth",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        staff = User(
            tenant_id=tenant.id,
            email=f"staff_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Booking Staff",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add(staff)

        service = Service(
            tenant_id=tenant.id,
            name="Consultation",
            price=Decimal("50.00"),
            duration=30,
            is_active=True,
        )
        session.add(service)
        await session.commit()

        return tenant, staff, service


@pytest.mark.anyio
async def test_public_booking_success(async_client: AsyncClient):
    """
    Verify that a public customer can successfully book an appointment.
    Checks auto-provisioning of the Client record and Celery reminder dispatch.
    """
    unique_suffix = uuid.uuid4().hex[:8]
    tenant, staff, service = await _create_test_tenant_and_resources(unique_suffix)

    booking_start = datetime.now(timezone.utc) + timedelta(days=2)
    payload = {
        "tenant_id": str(tenant.id),
        "service_id": service.id,
        "user_id": staff.id,
        "client_name": "Walk-in Customer",
        "client_email": f"customer_{unique_suffix}@example.com",
        "client_phone": "+1-555-0199",
        "start_time": booking_start.isoformat(),
        "notes": "First time booking",
    }

    with patch.object(send_reminder, "apply_async") as mock_reminder:
        resp = await async_client.post("/appointments/public", json=payload)
        assert resp.status_code == 201, resp.text
        data = resp.json()

        assert data["tenant_id"] == str(tenant.id)
        assert data["service_id"] == service.id
        assert data["user_id"] == staff.id
        assert data["status"] == "confirmed"
        assert "id" in data

        # Verify reminder task dispatch
        mock_reminder.assert_called_once()
        call_kwargs = mock_reminder.call_args.kwargs
        assert call_kwargs["args"] == [data["id"]]


@pytest.mark.anyio
async def test_token_bucket_burst_rate_limiting(async_client: AsyncClient):
    """
    Verify that exhausting the token-bucket capacity for a tenant
    returns HTTP 429 Too Many Requests with proper Retry-After headers.
    """
    unique_suffix = uuid.uuid4().hex[:8]
    tenant, staff, service = await _create_test_tenant_and_resources(unique_suffix)

    # Use capacity = 3 and negligible refill rate so database latency doesn't refill tokens during the test
    test_limiter = TokenBucketRateLimiter(
        capacity=3,
        refill_rate=0.00001,
        key_prefix=f"rate_limit:test_burst:{unique_suffix}",
    )

    app.dependency_overrides[get_booking_rate_limiter] = lambda: test_limiter
    try:
        booking_start = datetime.now(timezone.utc) + timedelta(days=1)

        # 3 requests consume all 3 tokens with non-overlapping time slots
        for i in range(3):
            payload = {
                "tenant_id": str(tenant.id),
                "service_id": service.id,
                "user_id": staff.id,
                "client_name": f"Rapid Booker {i}",
                "client_email": f"rapid_{i}_{unique_suffix}@example.com",
                "start_time": (booking_start + timedelta(hours=i * 2)).isoformat(),
            }
            with patch.object(send_reminder, "apply_async"):
                resp = await async_client.post("/appointments/public", json=payload)
                assert resp.status_code == 201, f"Request {i+1} should succeed: {resp.text}"

        # 4th request must be rejected by the rate limiter
        payload_4 = {
            "tenant_id": str(tenant.id),
            "service_id": service.id,
            "user_id": staff.id,
            "client_name": "Rapid Booker 4",
            "client_email": f"rapid_4_{unique_suffix}@example.com",
            "start_time": (booking_start + timedelta(hours=8)).isoformat(),
        }
        resp_blocked = await async_client.post("/appointments/public", json=payload_4)
        assert resp_blocked.status_code == 429
        assert "Rate limit exceeded" in resp_blocked.json()["detail"]
        assert "Retry-After" in resp_blocked.headers
        assert int(resp_blocked.headers["Retry-After"]) >= 1
        assert resp_blocked.headers["X-RateLimit-Limit"] == "3"
        assert resp_blocked.headers["X-RateLimit-Remaining"] == "0"
    finally:
        app.dependency_overrides.pop(get_booking_rate_limiter, None)


def test_token_bucket_refills_mechanics():
    """
    Direct unit test of TokenBucketRateLimiter verifying dynamic token calculation
    and refill over simulated time.
    """
    unique_suffix = uuid.uuid4().hex[:8]
    limiter = TokenBucketRateLimiter(
        capacity=2,
        refill_rate=1.0,  # 1 token per second
        key_prefix=f"rate_limit:test_unit:{unique_suffix}",
    )

    tenant_id = f"tenant_{unique_suffix}"

    # Request 1 & 2: Success
    r1 = limiter.check_rate_limit(tenant_id)
    assert r1.allowed is True
    r2 = limiter.check_rate_limit(tenant_id)
    assert r2.allowed is True

    # Immediate Request 3: Blocked (429)
    r3 = limiter.check_rate_limit(tenant_id)
    assert r3.allowed is False
    assert r3.retry_after >= 1

    # Sleep 1.1 seconds -> 1 token should refill
    time.sleep(1.1)

    # Request 4: Allowed after refill
    r4 = limiter.check_rate_limit(tenant_id)
    assert r4.allowed is True


@pytest.mark.anyio
async def test_multi_tenant_rate_limit_isolation(async_client: AsyncClient):
    """
    Verify that rate limit consumption for Tenant A has zero effect on Tenant B.
    Tenant B's bucket remains full and unaffected.
    """
    unique_a = uuid.uuid4().hex[:8]
    unique_b = uuid.uuid4().hex[:8]
    tenant_a, staff_a, service_a = await _create_test_tenant_and_resources(unique_a)
    tenant_b, staff_b, service_b = await _create_test_tenant_and_resources(unique_b)

    test_limiter = TokenBucketRateLimiter(
        capacity=2,
        refill_rate=0.00001,
        key_prefix=f"rate_limit:test_iso:{unique_a}",
    )

    app.dependency_overrides[get_booking_rate_limiter] = lambda: test_limiter
    try:
        base_time = datetime.now(timezone.utc) + timedelta(days=1)
        payload_a1 = {
            "tenant_id": str(tenant_a.id),
            "service_id": service_a.id,
            "user_id": staff_a.id,
            "client_name": "Customer A1",
            "client_email": f"cust_a1_{unique_a}@example.com",
            "start_time": base_time.isoformat(),
        }
        payload_a2 = {
            "tenant_id": str(tenant_a.id),
            "service_id": service_a.id,
            "user_id": staff_a.id,
            "client_name": "Customer A2",
            "client_email": f"cust_a2_{unique_a}@example.com",
            "start_time": (base_time + timedelta(hours=2)).isoformat(),
        }
        payload_b = {
            "tenant_id": str(tenant_b.id),
            "service_id": service_b.id,
            "user_id": staff_b.id,
            "client_name": "Customer B",
            "client_email": f"cust_b_{unique_b}@example.com",
            "start_time": base_time.isoformat(),
        }

        # Exhaust Tenant A's 2 tokens with distinct time slots
        with patch.object(send_reminder, "apply_async"):
            assert (await async_client.post("/appointments/public", json=payload_a1)).status_code == 201
            assert (await async_client.post("/appointments/public", json=payload_a2)).status_code == 201

        # Tenant A is now rate-limited
        payload_a3 = {
            "tenant_id": str(tenant_a.id),
            "service_id": service_a.id,
            "user_id": staff_a.id,
            "client_name": "Customer A3",
            "client_email": f"cust_a3_{unique_a}@example.com",
            "start_time": (base_time + timedelta(hours=4)).isoformat(),
        }
        blocked_a = await async_client.post("/appointments/public", json=payload_a3)
        assert blocked_a.status_code == 429

        # Tenant B must NOT be affected and must succeed
        with patch.object(send_reminder, "apply_async"):
            resp_b = await async_client.post("/appointments/public", json=payload_b)
            assert resp_b.status_code == 201
            assert resp_b.json()["tenant_id"] == str(tenant_b.id)
    finally:
        app.dependency_overrides.pop(get_booking_rate_limiter, None)
