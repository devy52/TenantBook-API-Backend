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
from core.config import settings
from core.database import get_db
from core.security import create_access_token, hash_password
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


@pytest.mark.anyio
async def test_create_appointment_schedules_reminder(async_client: AsyncClient):
    """
    Verify that creating an appointment via POST /appointments persists the record
    and dispatches send_reminder.apply_async with args=[id] and eta=start_time - 24 hours.
    """
    unique_suffix = uuid.uuid4().hex[:8]

    async with TestSessionLocal() as session:
        # 1. Create Tenant
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Booking Salon {unique_suffix}",
            slug=f"booking-salon-{unique_suffix}",
            plan="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        # 2. Create Owner user
        owner = User(
            tenant_id=tenant.id,
            email=f"owner_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Salon Owner",
            role=UserRole.OWNER,
            is_active=True,
        )
        session.add(owner)

        # 3. Create Staff user
        staff = User(
            tenant_id=tenant.id,
            email=f"staff_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Stylist Bob",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add(staff)

        # 4. Create Client
        client = Client(
            tenant_id=tenant.id,
            name="Jane Customer",
            email=f"client_{unique_suffix}@example.com",
            phone="+1-555-1234",
        )
        session.add(client)

        # 5. Create Service
        service = Service(
            tenant_id=tenant.id,
            name="Blowout & Style",
            description="Full blowout with wash",
            price=Decimal("50.00"),
            duration=30,
            is_active=True,
        )
        session.add(service)
        await session.commit()
        await session.refresh(tenant)
        await session.refresh(owner)
        await session.refresh(staff)
        await session.refresh(client)
        await session.refresh(service)

    # Issue auth token for the owner
    token = create_access_token({"sub": str(owner.id), "email": owner.email})
    auth_headers = {"Authorization": f"Bearer {token}"}

    appointment_start = datetime.now(timezone.utc) + timedelta(days=3)
    appointment_end = appointment_start + timedelta(minutes=30)
    expected_eta = appointment_start - timedelta(hours=24)

    payload = {
        "client_id": client.id,
        "service_id": service.id,
        "user_id": staff.id,
        "start_time": appointment_start.isoformat(),
        "end_time": appointment_end.isoformat(),
        "status": "confirmed",
        "notes": "VIP Client booking",
    }

    with patch.object(send_reminder, "apply_async", return_value=MagicMock()) as mock_apply_async:
        response = await async_client.post("/appointments", json=payload, headers=auth_headers)

        assert response.status_code == 201
        data = response.json()
        assert data["client_id"] == client.id
        assert data["service_id"] == service.id
        assert data["user_id"] == staff.id
        assert data["status"] == "confirmed"
        assert data["notes"] == "VIP Client booking"
        appointment_id = data["id"]

        # Verify send_reminder.apply_async was called with correct arguments
        mock_apply_async.assert_called_once()
        call_kwargs = mock_apply_async.call_args.kwargs
        assert call_kwargs["args"] == [appointment_id]
        
        # Verify ETA is exactly 24 hours prior to appointment start
        called_eta = call_kwargs["eta"]
        assert abs((called_eta - expected_eta).total_seconds()) < 2.0


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
