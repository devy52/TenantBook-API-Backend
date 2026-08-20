import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid
import pytest
from unittest.mock import patch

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


def test_celery_crash_resilience_configuration():
    """
    Verify that Celery is configured with:
    1. task_acks_late = True (prevent lost tasks on mid-task crash)
    2. task_reject_on_worker_lost = True (requeue tasks if worker is abruptly killed)
    3. JSON serialization and UTC timezone
    """
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.task_track_started is True
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.result_serializer == "json"
    assert celery_app.conf.enable_utc is True


@pytest.mark.anyio
async def test_reminder_idempotency_deduplication():
    """
    Test that executing a task for an appointment twice does not duplicate processing.
    Second run should be skipped due to the idempotency guard.
    """
    unique_suffix = uuid.uuid4().hex[:8]

    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Resilience Salon {unique_suffix}",
            slug=f"resilience-salon-{unique_suffix}",
            plan="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        staff = User(
            tenant_id=tenant.id,
            email=f"staff_resilience_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Resilience Staff",
            role=UserRole.STAFF,
            is_active=True,
        )
        client = Client(
            tenant_id=tenant.id,
            name="Resilience Client",
            email=f"client_resilience_{unique_suffix}@example.com",
        )
        service = Service(
            tenant_id=tenant.id,
            name="Resilience Service",
            price=Decimal("50.00"),
            duration=30,
            is_active=True,
        )
        session.add_all([staff, client, service])
        await session.flush()

        appointment = Appointment(
            tenant_id=tenant.id,
            client_id=client.id,
            service_id=service.id,
            user_id=staff.id,
            start_time=datetime.now(timezone.utc) + timedelta(minutes=30),  # Near-future appointment
            end_time=datetime.now(timezone.utc) + timedelta(minutes=60),
            status=AppointmentStatus.CONFIRMED,
            notes="Near future booking",
        )
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)
        appt_id = appointment.id

    # First execution: Should successfully dispatch
    first_result = send_reminder(appt_id)  # type: ignore
    assert first_result["status"] == "sent"
    assert first_result["appointment_id"] == appt_id
    assert "Resilience Client" in first_result["client_name"]

    # Second execution (e.g. re-delivered after worker recovery): Should be skipped
    second_result = send_reminder(appt_id)  # type: ignore
    assert second_result["status"] == "skipped"
    assert "idempotency" in second_result["reason"].lower() or "already" in second_result["reason"].lower()


@pytest.mark.anyio
async def test_near_future_appointment_and_worker_resilience():
    """
    Test near-future appointment creation and simulate worker crash mid-task.
    Confirm that if worker is killed mid-task before acknowledgment / claim,
    re-running completes the task without losing processing.
    """
    unique_suffix = uuid.uuid4().hex[:8]

    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"NearFuture Studio {unique_suffix}",
            slug=f"near-future-{unique_suffix}",
            plan="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        staff = User(
            tenant_id=tenant.id,
            email=f"near_staff_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Sarah Stylist",
            role=UserRole.STAFF,
            is_active=True,
        )
        client = Client(
            tenant_id=tenant.id,
            name="David NearFuture",
            email=f"david_{unique_suffix}@example.com",
        )
        service = Service(
            tenant_id=tenant.id,
            name="Quick Cut",
            price=Decimal("40.00"),
            duration=20,
            is_active=True,
        )
        session.add_all([staff, client, service])
        await session.flush()

        # Near-future appointment: starting in 1 hour
        now_utc = datetime.now(timezone.utc)
        appointment = Appointment(
            tenant_id=tenant.id,
            client_id=client.id,
            service_id=service.id,
            user_id=staff.id,
            start_time=now_utc + timedelta(hours=1),
            end_time=now_utc + timedelta(hours=1, minutes=20),
            status=AppointmentStatus.CONFIRMED,
        )
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)
        appt_id = appointment.id

    # Simulate mid-task kill: Task starts but gets interrupted before completing
    # In Celery with task_acks_late=True, Redis does not acknowledge the message.
    # When worker restarts, task is retried.
    with patch("tasks.reminders._fetch_and_dispatch_reminder", side_effect=KeyboardInterrupt("Worker Killed SIGKILL")):
        with pytest.raises(KeyboardInterrupt):
            send_reminder(appt_id)  # type: ignore

    # Worker restarts and processes the task to completion
    recovery_result = send_reminder(appt_id)  # type: ignore
    assert recovery_result["status"] == "sent"
    assert recovery_result["appointment_id"] == appt_id
    assert recovery_result["client_name"] == "David NearFuture"
