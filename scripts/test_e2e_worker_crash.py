import sys
import argparse
from pathlib import Path

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from core.config import settings
from core.security import hash_password
from models.tenant import Tenant
from models.user import User, UserRole
from models.client import Client
from models.service import Service
from models.appointment import Appointment, AppointmentStatus
from tasks.reminders import send_reminder


async def setup_test_appointment():
    engine = create_async_engine(settings.DATABASE_URL, poolclass=pool.NullPool)
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    
    unique_suffix = uuid.uuid4().hex[:8]
    async with session_factory() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"E2E Worker Studio {unique_suffix}",
            slug=f"e2e-worker-{unique_suffix}",
            plan="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        staff = User(
            tenant_id=tenant.id,
            email=f"e2e_staff_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="E2E Stylist",
            role=UserRole.STAFF,
            is_active=True,
        )
        client = Client(
            tenant_id=tenant.id,
            name="E2E Customer",
            email=f"e2e_customer_{unique_suffix}@example.com",
            phone="+1-555-8888",
        )
        service = Service(
            tenant_id=tenant.id,
            name="E2E Haircut",
            price=Decimal("65.00"),
            duration=30,
            is_active=True,
        )
        session.add_all([staff, client, service])
        await session.flush()

        # Near-future appointment starting in 30 minutes
        appointment = Appointment(
            tenant_id=tenant.id,
            client_id=client.id,
            service_id=service.id,
            user_id=staff.id,
            start_time=datetime.now(timezone.utc) + timedelta(minutes=30),
            end_time=datetime.now(timezone.utc) + timedelta(minutes=60),
            status=AppointmentStatus.CONFIRMED,
            notes="E2E Worker test booking",
        )
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)
        appt_id = appointment.id
    
    await engine.dispose()
    return appt_id


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--step", choices=["dispatch", "verify-duplicate"], required=True)
    parser.add_argument("--appt-id", type=int, default=None)
    args = parser.parse_args()

    if args.step == "dispatch":
        print("=== Step 1: Creating near-future appointment in database ===")
        appt_id = asyncio.run(setup_test_appointment())
        print(f"Created appointment #{appt_id}")

        print("\n=== Step 2: Dispatching Celery reminder task for near-future appointment ===")
        async_res = send_reminder.apply_async(args=[appt_id]) # type: ignore
        print(f"Dispatched task id={async_res.id}")

        print("\n=== Step 3: Waiting for Celery worker to pick up and process task ===")
        result = async_res.get(timeout=25)
        print(f"Worker Task Result: {result}")
        assert result["status"] == "sent"
        assert result["appointment_id"] == appt_id
        print(f"APPOINTMENT_ID={appt_id}")
        print("SUCCESS_DISPATCH")

    elif args.step == "verify-duplicate":
        appt_id = args.appt_id
        assert appt_id is not None, "appt-id is required for verify-duplicate"
        print(f"\n=== Triggering duplicate task execution for appointment #{appt_id} ===")
        async_res = send_reminder.apply_async(args=[appt_id]) #type: ignore
        result = async_res.get(timeout=25)
        print(f"Duplicate Run Result: {result}")
        assert result["status"] == "skipped"
        assert "idempotency" in result["reason"].lower() or "already" in result["reason"].lower()
        print("SUCCESS_DUPLICATE_SKIPPED")


if __name__ == "__main__":
    main()
