import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from main import app
from core.config import settings
from core.database import get_db
from core.security import hash_password
from models.tenant import Tenant
from models.user import User, UserRole
from models.client import Client
from models.service import Service
from models.appointment import Appointment, AppointmentStatus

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


@pytest.fixture
async def setup_test_appointment():
    """Helper fixture to create a tenant and a pending appointment."""
    unique_suffix = uuid.uuid4().hex[:8]
    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Webhook Tenant {unique_suffix}",
            slug=f"webhook-tenant-{unique_suffix}",
            plan="growth",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        staff = User(
            tenant_id=tenant.id,
            email=f"webhook_staff_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Webhook Staff",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add(staff)
        await session.flush()

        client = Client(
            tenant_id=tenant.id,
            name="Webhook Client",
            email=f"client_{unique_suffix}@example.com",
            phone="+100000000",
        )
        session.add(client)
        await session.flush()

        service = Service(
            tenant_id=tenant.id,
            name="Webhook Service",
            price=Decimal("40.00"),
            duration=30,
            is_active=True,
        )
        session.add(service)
        await session.flush()

        start_time = datetime.now(timezone.utc) + timedelta(days=3)
        appointment = Appointment(
            tenant_id=tenant.id,
            client_id=client.id,
            service_id=service.id,
            user_id=staff.id,
            start_time=start_time,
            end_time=start_time + timedelta(minutes=30),
            status=AppointmentStatus.PENDING,
            notes="Initial pending state",
        )
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)

        return {
            "tenant": tenant,
            "appointment": appointment,
            "unique_suffix": unique_suffix,
        }


@pytest.mark.anyio
async def test_webhook_payment_succeeded_and_idempotency(
    async_client: AsyncClient, setup_test_appointment
):
    """
    Verify webhook idempotency requirement:
    - 1st delivery of event_id -> transitions Appointment status from PENDING to CONFIRMED (status: processed).
    - 2nd delivery of same event_id -> returns status: duplicate, single state change preserved.
    """
    data = setup_test_appointment
    tenant = data["tenant"]
    appointment = data["appointment"]
    event_id = f"evt_{uuid.uuid4().hex}"

    webhook_payload = {
        "event_id": event_id,
        "event_type": "appointment.payment_succeeded",
        "tenant_id": str(tenant.id),
        "data": {
            "appointment_id": appointment.id,
            "amount_cents": 4000,
        },
    }

    # 1. First webhook transmission
    resp1 = await async_client.post("/webhooks", json=webhook_payload)
    assert resp1.status_code == 200, resp1.text
    body1 = resp1.json()
    assert body1["status"] == "processed"
    assert body1["event_id"] == event_id

    # Verify appointment transitioned to CONFIRMED in DB
    async with TestSessionLocal() as session:
        stmt = select(Appointment).where(Appointment.id == appointment.id)
        res = await session.execute(stmt)
        updated_app = res.scalar_one()
        assert updated_app.status == AppointmentStatus.CONFIRMED

    # 2. Second transmission of the exact same webhook payload
    resp2 = await async_client.post("/webhooks", json=webhook_payload)
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["status"] == "duplicate"
    assert body2["event_id"] == event_id
    assert "already processed" in body2["message"].lower()

    # Verify appointment is still CONFIRMED (state unchanged)
    async with TestSessionLocal() as session:
        stmt = select(Appointment).where(Appointment.id == appointment.id)
        res = await session.execute(stmt)
        still_app = res.scalar_one()
        assert still_app.status == AppointmentStatus.CONFIRMED


@pytest.mark.anyio
async def test_webhook_cancelled_event(async_client: AsyncClient, setup_test_appointment):
    """
    Verify that webhook event 'appointment.cancelled' transitions status to CANCELLED.
    """
    data = setup_test_appointment
    tenant = data["tenant"]
    appointment = data["appointment"]
    event_id = f"evt_cancel_{uuid.uuid4().hex}"

    webhook_payload = {
        "event_id": event_id,
        "event_type": "appointment.cancelled",
        "tenant_id": str(tenant.id),
        "data": {
            "appointment_id": appointment.id,
            "reason": "customer_refund_requested",
        },
    }

    resp = await async_client.post("/webhooks", json=webhook_payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "processed"

    # Verify appointment transitioned to CANCELLED in DB
    async with TestSessionLocal() as session:
        stmt = select(Appointment).where(Appointment.id == appointment.id)
        res = await session.execute(stmt)
        cancelled_app = res.scalar_one()
        assert cancelled_app.status == AppointmentStatus.CANCELLED


@pytest.mark.anyio
async def test_webhook_completed_event(async_client: AsyncClient, setup_test_appointment):
    """
    Verify that webhook event 'appointment.completed' transitions status to COMPLETED.
    """
    data = setup_test_appointment
    tenant = data["tenant"]
    appointment = data["appointment"]
    event_id = f"evt_complete_{uuid.uuid4().hex}"

    webhook_payload = {
        "event_id": event_id,
        "event_type": "appointment.completed",
        "tenant_id": str(tenant.id),
        "data": {
            "appointment_id": appointment.id,
        },
    }

    resp = await async_client.post("/webhooks", json=webhook_payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "processed"

    async with TestSessionLocal() as session:
        stmt = select(Appointment).where(Appointment.id == appointment.id)
        res = await session.execute(stmt)
        completed_app = res.scalar_one()
        assert completed_app.status == AppointmentStatus.COMPLETED


@pytest.mark.anyio
async def test_webhook_non_existent_appointment_handled_gracefully(
    async_client: AsyncClient, setup_test_appointment
):
    """
    Verify that receiving a webhook for a non-existent appointment ID
    completes without throwing an unhandled exception.
    """
    data = setup_test_appointment
    tenant = data["tenant"]
    event_id = f"evt_missing_{uuid.uuid4().hex}"

    webhook_payload = {
        "event_id": event_id,
        "event_type": "appointment.payment_succeeded",
        "tenant_id": str(tenant.id),
        "data": {
            "appointment_id": 999999,
        },
    }

    resp = await async_client.post("/webhooks", json=webhook_payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "processed"
