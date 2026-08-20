import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid
import pytest

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from core.config import settings
from core.security import hash_password
from models.tenant import Tenant
from models.user import User, UserRole
from models.client import Client
from models.service import Service
from models.appointment import Appointment, AppointmentStatus
from tasks.celery_app import celery_app
from tasks.reminders import send_reminder

test_engine = create_async_engine(settings.DATABASE_URL, poolclass=pool.NullPool)
TestSessionLocal = async_sessionmaker(
    bind=test_engine,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)



@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_celery_configuration():
    """Verify Celery app configuration settings."""
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.result_serializer == "json"
    assert celery_app.conf.enable_utc is True
    assert "tasks.reminders.send_reminder" in celery_app.tasks


@pytest.mark.anyio
async def test_send_reminder_success():
    """Test successful reminder dispatch for a confirmed appointment."""
    unique_suffix = uuid.uuid4().hex[:8]

    async with TestSessionLocal() as session:
        # Create test tenant
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Reminder Salon {unique_suffix}",
            slug=f"reminder-salon-{unique_suffix}",
            plan="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        # Create staff user
        staff = User(
            tenant_id=tenant.id,
            email=f"staff_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Jane Stylist",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add(staff)

        # Create client
        client = Client(
            tenant_id=tenant.id,
            name="John Customer",
            email=f"client_{unique_suffix}@example.com",
            phone="+1-555-0999",
        )
        session.add(client)

        # Create service
        service = Service(
            tenant_id=tenant.id,
            name="Deluxe Haircut",
            description="Complete haircut & wash",
            price=Decimal("75.00"),
            duration=45,
            is_active=True,
        )
        session.add(service)
        await session.flush()

        # Create confirmed appointment
        appointment_time = datetime.now(timezone.utc) + timedelta(days=2)
        appointment = Appointment(
            tenant_id=tenant.id,
            client_id=client.id,
            service_id=service.id,
            user_id=staff.id,
            start_time=appointment_time,
            end_time=appointment_time + timedelta(minutes=45),
            status=AppointmentStatus.CONFIRMED,
            notes="Prefers herbal shampoo",
        )
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)
        appt_id = appointment.id

    # Execute the Celery task directly
    result = send_reminder(appt_id)  # type: ignore

    assert result["status"] == "sent"
    assert result["appointment_id"] == appt_id
    assert result["client_name"] == "John Customer"
    assert result["service_name"] == "Deluxe Haircut"
    assert result["staff_name"] == "Jane Stylist"
    assert "John Customer" in result["message"]
    assert "Deluxe Haircut" in result["message"]


@pytest.mark.anyio
async def test_send_reminder_cancelled_appointment():
    """Test that cancelled appointments are skipped."""
    unique_suffix = uuid.uuid4().hex[:8]

    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Cancel Spa {unique_suffix}",
            slug=f"cancel-spa-{unique_suffix}",
            plan="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        staff = User(
            tenant_id=tenant.id,
            email=f"staff_cancel_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Mark Therapist",
            role=UserRole.STAFF,
            is_active=True,
        )
        client = Client(
            tenant_id=tenant.id,
            name="Alice Cancel",
            email=f"alice_{unique_suffix}@example.com",
        )
        service = Service(
            tenant_id=tenant.id,
            name="Massage",
            price=Decimal("90.00"),
            duration=60,
            is_active=True,
        )
        session.add_all([staff, client, service])
        await session.flush()

        appointment = Appointment(
            tenant_id=tenant.id,
            client_id=client.id,
            service_id=service.id,
            user_id=staff.id,
            start_time=datetime.now(timezone.utc) + timedelta(days=1),
            end_time=datetime.now(timezone.utc) + timedelta(days=1, hours=1),
            status=AppointmentStatus.CANCELLED,
        )
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)
        appt_id = appointment.id

    result = send_reminder(appt_id)  # type: ignore
    assert result["status"] == "skipped"
    assert "cancelled" in result["reason"].lower()


def test_send_reminder_non_existent():
    """Test that querying a non-existent appointment returns skipped status."""
    result = send_reminder(9999999)  # type: ignore
    assert result["status"] == "skipped"
    assert "does not exist" in result["reason"].lower()


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
