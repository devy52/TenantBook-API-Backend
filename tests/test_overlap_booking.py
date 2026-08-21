import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.exc import IntegrityError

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
async def setup_tenant_and_staff():
    """Helper fixture to set up an isolated tenant, staff, client, and service."""
    unique_suffix = uuid.uuid4().hex[:8]
    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Overlap Salon {unique_suffix}",
            slug=f"overlap-salon-{unique_suffix}",
            plan="pro",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        staff1 = User(
            tenant_id=tenant.id,
            email=f"staff1_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Staff One",
            role=UserRole.STAFF,
            is_active=True,
        )
        staff2 = User(
            tenant_id=tenant.id,
            email=f"staff2_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Staff Two",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add_all([staff1, staff2])
        await session.flush()

        client = Client(
            tenant_id=tenant.id,
            name="Jane Doe",
            email=f"jane_{unique_suffix}@example.com",
            phone="+1234567890",
        )
        session.add(client)

        service = Service(
            tenant_id=tenant.id,
            name="Haircut & Styling",
            price=Decimal("65.00"),
            duration=60,
            is_active=True,
        )
        session.add(service)
        await session.commit()

        token = create_access_token({"sub": str(staff1.id), "tenant_id": str(tenant.id)})

        return {
            "tenant": tenant,
            "staff1": staff1,
            "staff2": staff2,
            "client": client,
            "service": service,
            "token": token,
        }


@pytest.mark.anyio
@patch("app.api.appointments.send_reminder.apply_async")
async def test_service_layer_overlap_rejected_authenticated(
    mock_reminder, async_client: AsyncClient, setup_tenant_and_staff
):
    """
    Test that creating an overlapping appointment for the same staff member
    is rejected at the service layer with HTTP 409 ConflictError.
    """
    data = setup_tenant_and_staff
    headers = {"Authorization": f"Bearer {data['token']}"}

    base_time = datetime(2026, 9, 15, 10, 0, 0, tzinfo=timezone.utc)

    # 1. Book first appointment [10:00 - 11:00]
    payload1 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "start_time": base_time.isoformat(),
        "end_time": (base_time + timedelta(hours=1)).isoformat(),
        "status": "confirmed",
        "notes": "First booking",
    }
    resp1 = await async_client.post("/appointments", json=payload1, headers=headers)
    assert resp1.status_code == 201, resp1.text

    # 2. Attempt to book overlapping appointment [10:30 - 11:30]
    payload2 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "start_time": (base_time + timedelta(minutes=30)).isoformat(),
        "end_time": (base_time + timedelta(minutes=90)).isoformat(),
        "status": "confirmed",
        "notes": "Overlapping booking",
    }
    resp2 = await async_client.post("/appointments", json=payload2, headers=headers)
    assert resp2.status_code == 409, resp2.text
    err_body = resp2.json()
    assert err_body["error"]["code"] == "CONFLICT"
    assert "already booked" in err_body["error"]["message"].lower()


@pytest.mark.anyio
@patch("app.api.appointments.send_reminder.apply_async")
async def test_service_layer_overlap_rejected_public_booking(
    mock_reminder, async_client: AsyncClient, setup_tenant_and_staff
):
    """
    Test that public booking endpoint rejects overlapping appointments for the same staff member.
    """
    data = setup_tenant_and_staff
    base_time = datetime(2026, 9, 16, 14, 0, 0, tzinfo=timezone.utc)

    # 1. First public booking [14:00 - 15:00]
    public_payload1 = {
        "tenant_id": str(data["tenant"].id),
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "client_name": "Public User 1",
        "client_email": "public1@example.com",
        "start_time": base_time.isoformat(),
        "end_time": (base_time + timedelta(hours=1)).isoformat(),
    }
    resp1 = await async_client.post("/appointments/public", json=public_payload1)
    assert resp1.status_code == 201, resp1.text

    # 2. Overlapping public booking [14:15 - 15:15]
    public_payload2 = {
        "tenant_id": str(data["tenant"].id),
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "client_name": "Public User 2",
        "client_email": "public2@example.com",
        "start_time": (base_time + timedelta(minutes=15)).isoformat(),
        "end_time": (base_time + timedelta(minutes=75)).isoformat(),
    }
    resp2 = await async_client.post("/appointments/public", json=public_payload2)
    assert resp2.status_code == 409, resp2.text
    err_body = resp2.json()
    assert err_body["error"]["code"] == "CONFLICT"


@pytest.mark.anyio
@patch("app.api.appointments.send_reminder.apply_async")
async def test_adjacent_back_to_back_bookings_allowed(
    mock_reminder, async_client: AsyncClient, setup_tenant_and_staff
):
    """
    Test that adjacent back-to-back bookings [10:00 - 11:00] and [11:00 - 12:00]
    are ALLOWED and not flagged as overlaps (verifying '[)' half-open interval logic).
    """
    data = setup_tenant_and_staff
    headers = {"Authorization": f"Bearer {data['token']}"}

    base_time = datetime(2026, 9, 17, 10, 0, 0, tzinfo=timezone.utc)

    # 1. Slot 1 [10:00 - 11:00]
    slot1 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "start_time": base_time.isoformat(),
        "end_time": (base_time + timedelta(hours=1)).isoformat(),
        "status": "confirmed",
    }
    resp1 = await async_client.post("/appointments", json=slot1, headers=headers)
    assert resp1.status_code == 201, resp1.text

    # 2. Slot 2 [11:00 - 12:00] (Adjacent, touches at 11:00)
    slot2 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "start_time": (base_time + timedelta(hours=1)).isoformat(),
        "end_time": (base_time + timedelta(hours=2)).isoformat(),
        "status": "confirmed",
    }
    resp2 = await async_client.post("/appointments", json=slot2, headers=headers)
    assert resp2.status_code == 201, resp2.text


@pytest.mark.anyio
@patch("app.api.appointments.send_reminder.apply_async")
async def test_cancelled_appointment_does_not_block_slot(
    mock_reminder, async_client: AsyncClient, setup_tenant_and_staff
):
    """
    Test that a cancelled appointment frees up the time slot for a new booking.
    """
    data = setup_tenant_and_staff
    headers = {"Authorization": f"Bearer {data['token']}"}

    base_time = datetime(2026, 9, 18, 10, 0, 0, tzinfo=timezone.utc)

    # 1. Book first appointment [10:00 - 11:00]
    payload1 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "start_time": base_time.isoformat(),
        "end_time": (base_time + timedelta(hours=1)).isoformat(),
        "status": "confirmed",
    }
    resp1 = await async_client.post("/appointments", json=payload1, headers=headers)
    assert resp1.status_code == 201, resp1.text
    app1_id = resp1.json()["id"]

    # 2. Cancel the first appointment
    cancel_resp = await async_client.put(
        f"/appointments/{app1_id}",
        json={"status": "cancelled"},
        headers=headers,
    )
    assert cancel_resp.status_code == 200, cancel_resp.text

    # 3. New booking in exact same slot [10:00 - 11:00] succeeds
    payload2 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "start_time": base_time.isoformat(),
        "end_time": (base_time + timedelta(hours=1)).isoformat(),
        "status": "confirmed",
        "notes": "Re-booked slot",
    }
    resp2 = await async_client.post("/appointments", json=payload2, headers=headers)
    assert resp2.status_code == 201, resp2.text


@pytest.mark.anyio
@patch("app.api.appointments.send_reminder.apply_async")
async def test_different_staff_same_time_slot_allowed(
    mock_reminder, async_client: AsyncClient, setup_tenant_and_staff
):
    """
    Test that different staff members within the same tenant can be booked
    simultaneously in the exact same time slot.
    """
    data = setup_tenant_and_staff
    headers = {"Authorization": f"Bearer {data['token']}"}

    base_time = datetime(2026, 9, 19, 15, 0, 0, tzinfo=timezone.utc)

    # 1. Staff 1 booked [15:00 - 16:00]
    payload1 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff1"].id,
        "start_time": base_time.isoformat(),
        "end_time": (base_time + timedelta(hours=1)).isoformat(),
        "status": "confirmed",
    }
    resp1 = await async_client.post("/appointments", json=payload1, headers=headers)
    assert resp1.status_code == 201, resp1.text

    # 2. Staff 2 booked [15:00 - 16:00] (Same time, different staff -> Allowed)
    payload2 = {
        "client_id": data["client"].id,
        "service_id": data["service"].id,
        "user_id": data["staff2"].id,
        "start_time": base_time.isoformat(),
        "end_time": (base_time + timedelta(hours=1)).isoformat(),
        "status": "confirmed",
    }
    resp2 = await async_client.post("/appointments", json=payload2, headers=headers)
    assert resp2.status_code == 201, resp2.text


@pytest.mark.anyio
@patch("app.api.appointments.send_reminder.apply_async")
async def test_update_appointment_overlap_and_self_update(
    mock_reminder, async_client: AsyncClient, setup_tenant_and_staff
):
    """
    Test PUT /appointments/{id}:
    - Self-update (e.g. changing notes without changing time) succeeds.
    - Moving time to overlap with another appointment returns HTTP 409.
    """
    data = setup_tenant_and_staff
    headers = {"Authorization": f"Bearer {data['token']}"}

    base_time = datetime(2026, 9, 20, 9, 0, 0, tzinfo=timezone.utc)

    # 1. Appointment A [09:00 - 10:00]
    resp_a = await async_client.post(
        "/appointments",
        json={
            "client_id": data["client"].id,
            "service_id": data["service"].id,
            "user_id": data["staff1"].id,
            "start_time": base_time.isoformat(),
            "end_time": (base_time + timedelta(hours=1)).isoformat(),
            "status": "confirmed",
        },
        headers=headers,
    )
    assert resp_a.status_code == 201, resp_a.text
    id_a = resp_a.json()["id"]

    # 2. Appointment B [10:00 - 11:00]
    resp_b = await async_client.post(
        "/appointments",
        json={
            "client_id": data["client"].id,
            "service_id": data["service"].id,
            "user_id": data["staff1"].id,
            "start_time": (base_time + timedelta(hours=1)).isoformat(),
            "end_time": (base_time + timedelta(hours=2)).isoformat(),
            "status": "confirmed",
        },
        headers=headers,
    )
    assert resp_b.status_code == 201, resp_b.text
    id_b = resp_b.json()["id"]

    # 3. Update Appointment A notes (Self-update: no time conflict with self)
    resp_self = await async_client.put(
        f"/appointments/{id_a}",
        json={"notes": "Updated notes without shifting time"},
        headers=headers,
    )
    assert resp_self.status_code == 200, resp_self.text
    assert resp_self.json()["notes"] == "Updated notes without shifting time"

    # 4. Attempt to reschedule Appointment B into Appointment A's slot [09:30 - 10:30]
    resp_conflict = await async_client.put(
        f"/appointments/{id_b}",
        json={
            "start_time": (base_time + timedelta(minutes=30)).isoformat(),
            "end_time": (base_time + timedelta(minutes=90)).isoformat(),
        },
        headers=headers,
    )
    assert resp_conflict.status_code == 409, resp_conflict.text
    assert resp_conflict.json()["error"]["code"] == "CONFLICT"


@pytest.mark.anyio
async def test_postgres_gist_exclusion_constraint_defense_in_depth(setup_tenant_and_staff):
    """
    Test direct database insert that bypasses the service layer.
    Verifies that PostgreSQL's `no_overlapping_staff_appointments` EXCLUDE USING gist constraint
    triggers an IntegrityError/DBAPIError at the database storage engine level.
    """
    data = setup_tenant_and_staff
    base_time = datetime(2026, 9, 21, 11, 0, 0, tzinfo=timezone.utc)

    async with TestSessionLocal() as session:
        # 1. Insert first appointment directly in DB
        app1 = Appointment(
            tenant_id=data["tenant"].id,
            client_id=data["client"].id,
            service_id=data["service"].id,
            user_id=data["staff1"].id,
            start_time=base_time,
            end_time=base_time + timedelta(hours=1),
            status=AppointmentStatus.CONFIRMED,
        )
        session.add(app1)
        await session.commit()

        # 2. Insert second appointment directly in DB with overlapping time window
        app2 = Appointment(
            tenant_id=data["tenant"].id,
            client_id=data["client"].id,
            service_id=data["service"].id,
            user_id=data["staff1"].id,
            start_time=base_time + timedelta(minutes=30),
            end_time=base_time + timedelta(minutes=90),
            status=AppointmentStatus.CONFIRMED,
        )
        session.add(app2)

        # 3. Committing must fail at the PostgreSQL GiST exclusion constraint level
        with pytest.raises(IntegrityError) as exc_info:
            await session.commit()

        assert "no_overlapping_staff_appointments" in str(exc_info.value)
