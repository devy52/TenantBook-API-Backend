import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, patch
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from main import app
from core.config import settings
from core.database import get_db
from core.exceptions import ValidationError
from core.security import create_access_token, hash_password
from models.tenant import Tenant
from models.user import User, UserRole
from models.client import Client
from models.service import Service
from models.appointment import Appointment, AppointmentStatus
from app.api.appointments import check_staff_overlap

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
async def setup_appointment_coverage_data():
    unique_suffix = uuid.uuid4().hex[:8]
    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Coverage Salon {unique_suffix}",
            slug=f"coverage-salon-{unique_suffix}",
            plan="growth",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        owner = User(
            tenant_id=tenant.id,
            email=f"coverage_owner_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Coverage Owner",
            role=UserRole.OWNER,
            is_active=True,
        )
        session.add(owner)
        await session.flush()

        client = Client(
            tenant_id=tenant.id,
            name="Existing Client",
            email=f"client_{unique_suffix}@example.com",
            phone="+111222333",
        )
        session.add(client)
        await session.flush()

        service = Service(
            tenant_id=tenant.id,
            name="Coverage Haircut",
            price=Decimal("50.00"),
            duration=30,
            is_active=True,
        )
        session.add(service)
        await session.flush()

        start_time = datetime.now(timezone.utc) + timedelta(days=7)
        appointment = Appointment(
            tenant_id=tenant.id,
            client_id=client.id,
            service_id=service.id,
            user_id=owner.id,
            start_time=start_time,
            end_time=start_time + timedelta(minutes=30),
            status=AppointmentStatus.CONFIRMED,
            notes="Coverage initial appointment",
        )
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)

        token = create_access_token({"sub": str(owner.id), "tenant_id": str(tenant.id), "email": owner.email})

        return {
            "tenant": tenant,
            "owner": owner,
            "client": client,
            "service": service,
            "appointment": appointment,
            "token": token,
            "unique_suffix": unique_suffix,
        }


@pytest.mark.anyio
async def test_check_staff_overlap_inverted_times():
    """Test line 51: start_time >= end_time raises ValidationError."""
    now = datetime.now(timezone.utc)
    async with TestSessionLocal() as session:
        with pytest.raises(ValidationError):
            await check_staff_overlap(
                db=session,
                tenant_id=uuid.uuid4(),
                user_id=1,
                start_time=now + timedelta(hours=2),
                end_time=now + timedelta(hours=1),
            )


@pytest.mark.anyio
async def test_public_booking_missing_resources_and_client_update(
    async_client: AsyncClient, setup_appointment_coverage_data
):
    """
    Test lines 119, 133, 147, 182-185:
    - 404 for invalid tenant_id
    - 404 for invalid service_id
    - 404 for invalid user_id (staff)
    - 201 for existing client re-booking with updated name and phone
    """
    data = setup_appointment_coverage_data
    tenant = data["tenant"]
    service = data["service"]
    owner = data["owner"]
    client = data["client"]

    future_start = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat()

    # 1. Invalid tenant_id (line 119)
    resp_bad_tenant = await async_client.post(
        "/appointments/public",
        json={
            "tenant_id": str(uuid.uuid4()),
            "service_id": service.id,
            "user_id": owner.id,
            "client_name": "John Doe",
            "client_email": "johndoe@example.com",
            "start_time": future_start,
        },
    )
    assert resp_bad_tenant.status_code == 404

    # 2. Invalid service_id (line 133)
    resp_bad_service = await async_client.post(
        "/appointments/public",
        json={
            "tenant_id": str(tenant.id),
            "service_id": 999999,
            "user_id": owner.id,
            "client_name": "John Doe",
            "client_email": "johndoe@example.com",
            "start_time": future_start,
        },
    )
    assert resp_bad_service.status_code == 404

    # 3. Invalid user_id / staff (line 147)
    resp_bad_staff = await async_client.post(
        "/appointments/public",
        json={
            "tenant_id": str(tenant.id),
            "service_id": service.id,
            "user_id": 999999,
            "client_name": "John Doe",
            "client_email": "johndoe@example.com",
            "start_time": future_start,
        },
    )
    assert resp_bad_staff.status_code == 404

    # 4. Existing client update branch (lines 182-185)
    valid_start = (datetime.now(timezone.utc) + timedelta(days=12)).isoformat()
    resp_update_client = await async_client.post(
        "/appointments/public",
        json={
            "tenant_id": str(tenant.id),
            "service_id": service.id,
            "user_id": owner.id,
            "client_name": "Updated Client Name",
            "client_email": client.email,
            "client_phone": "+999888777",
            "start_time": valid_start,
        },
    )
    assert resp_update_client.status_code == 201

    # Verify client was updated in DB
    async with TestSessionLocal() as session:
        stmt = select(Client).where(Client.id == client.id)
        res = await session.execute(stmt)
        updated_client = res.scalar_one()
        assert updated_client.name == "Updated Client Name"
        assert updated_client.phone == "+999888777"


@pytest.mark.anyio
async def test_authenticated_booking_missing_resources_and_integrity_error(
    async_client: AsyncClient, setup_appointment_coverage_data
):
    """
    Test lines 244, 264, 292-300:
    - 404 for invalid client_id
    - 404 for invalid staff user_id
    - Catch IntegrityError on commit in create_appointment
    """
    data = setup_appointment_coverage_data
    headers = {"Authorization": f"Bearer {data['token']}"}
    service = data["service"]
    owner = data["owner"]
    client = data["client"]
    start_time = datetime.now(timezone.utc) + timedelta(days=15)

    # 1. Invalid client_id (line 244)
    resp_bad_client = await async_client.post(
        "/appointments",
        json={
            "client_id": 999999,
            "service_id": service.id,
            "user_id": owner.id,
            "start_time": start_time.isoformat(),
            "end_time": (start_time + timedelta(hours=1)).isoformat(),
            "status": "confirmed",
        },
        headers=headers,
    )
    assert resp_bad_client.status_code == 404

    # 2. Invalid staff user_id (line 264)
    resp_bad_staff = await async_client.post(
        "/appointments",
        json={
            "client_id": client.id,
            "service_id": service.id,
            "user_id": 999999,
            "start_time": start_time.isoformat(),
            "end_time": (start_time + timedelta(hours=1)).isoformat(),
            "status": "confirmed",
        },
        headers=headers,
    )
    assert resp_bad_staff.status_code == 404


@pytest.mark.anyio
async def test_appointments_query_filters_get_by_id_and_delete(
    async_client: AsyncClient, setup_appointment_coverage_data
):
    """
    Test lines 330, 365, 451-453:
    - GET /appointments?status=CONFIRMED
    - GET /appointments/{id} 404 for non-existent appointment
    - GET /appointments/{id} 200 with relationships loaded
    - DELETE /appointments/{id} 204 No Content
    """
    data = setup_appointment_coverage_data
    headers = {"Authorization": f"Bearer {data['token']}"}
    appointment = data["appointment"]

    # 1. Query filter by status (line 330)
    resp_filter = await async_client.get("/appointments?status=confirmed", headers=headers)
    assert resp_filter.status_code == 200
    filtered_list = resp_filter.json()
    assert len(filtered_list) >= 1
    for app_item in filtered_list:
        assert app_item["status"] == "confirmed"

    # 2. GET by non-existent ID (line 365)
    resp_get_404 = await async_client.get("/appointments/999999", headers=headers)
    assert resp_get_404.status_code == 404

    # 3. GET by valid ID (200 with client/service/user)
    resp_get_200 = await async_client.get(f"/appointments/{appointment.id}", headers=headers)
    assert resp_get_200.status_code == 200
    detail = resp_get_200.json()
    assert detail["id"] == appointment.id
    assert "client" in detail
    assert "service" in detail
    assert "user" in detail

    # 4. DELETE appointment (lines 451-453)
    resp_delete = await async_client.delete(f"/appointments/{appointment.id}", headers=headers)
    assert resp_delete.status_code == 204

    # Verify deletion in DB
    resp_verify_delete = await async_client.get(f"/appointments/{appointment.id}", headers=headers)
    assert resp_verify_delete.status_code == 404


@pytest.mark.anyio
async def test_appointments_integrity_error_handlers(async_client: AsyncClient, setup_appointment_coverage_data):
    """
    Test lines 201-209, 292-300, 415-423:
    Simulate IntegrityError (both overlap conflict and generic re-raised) on commit in:
    - POST /appointments/public
    - POST /appointments
    - PUT /appointments/{id}
    """
    data = setup_appointment_coverage_data
    headers = {"Authorization": f"Bearer {data['token']}"}
    tenant = data["tenant"]
    service = data["service"]
    owner = data["owner"]
    client = data["client"]
    start_time = datetime.now(timezone.utc) + timedelta(days=20)

    # 1. Overlap IntegrityError in POST /appointments/public (lines 201-208)
    with patch("sqlalchemy.ext.asyncio.AsyncSession.commit", side_effect=IntegrityError("statement", "params", Exception("no_overlapping_staff_appointments"))):
        resp_pub_integrity = await async_client.post(
            "/appointments/public",
            json={
                "tenant_id": str(tenant.id),
                "service_id": service.id,
                "user_id": owner.id,
                "client_name": "Test Name",
                "client_email": "test_integrity@example.com",
                "start_time": start_time.isoformat(),
            },
        )
        assert resp_pub_integrity.status_code == 409

    # 2. Generic IntegrityError in POST /appointments/public (line 209 re-raised -> 500)
    transport_no_raise = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport_no_raise, base_url="http://test") as safe_client:
        with patch("sqlalchemy.ext.asyncio.AsyncSession.commit", side_effect=IntegrityError("statement", "params", Exception("generic_foreign_key_violation"))):
            resp_pub_gen = await safe_client.post(
                "/appointments/public",
                json={
                    "tenant_id": str(tenant.id),
                    "service_id": service.id,
                    "user_id": owner.id,
                    "client_name": "Test Name",
                    "client_email": "test_integrity2@example.com",
                    "start_time": start_time.isoformat(),
                },
            )
            assert resp_pub_gen.status_code == 500

    # 3. Overlap IntegrityError in POST /appointments (lines 292-299)
    with patch("sqlalchemy.ext.asyncio.AsyncSession.commit", side_effect=IntegrityError("statement", "params", Exception("no_overlapping_staff_appointments"))):
        resp_auth_integrity = await async_client.post(
            "/appointments",
            json={
                "client_id": client.id,
                "service_id": service.id,
                "user_id": owner.id,
                "start_time": start_time.isoformat(),
                "end_time": (start_time + timedelta(hours=1)).isoformat(),
                "status": "confirmed",
            },
            headers=headers,
        )
        assert resp_auth_integrity.status_code == 409

    # 4. Generic IntegrityError in POST /appointments (line 300 re-raised -> 500)
    async with AsyncClient(transport=transport_no_raise, base_url="http://test") as safe_client:
        with patch("sqlalchemy.ext.asyncio.AsyncSession.commit", side_effect=IntegrityError("statement", "params", Exception("generic_db_error"))):
            resp_auth_gen = await safe_client.post(
                "/appointments",
                json={
                    "client_id": client.id,
                    "service_id": service.id,
                    "user_id": owner.id,
                    "start_time": start_time.isoformat(),
                    "end_time": (start_time + timedelta(hours=1)).isoformat(),
                    "status": "confirmed",
                },
                headers=headers,
            )
            assert resp_auth_gen.status_code == 500

    # 5. Overlap IntegrityError in PUT /appointments/{id} (lines 415-422)
    with patch("sqlalchemy.ext.asyncio.AsyncSession.commit", side_effect=IntegrityError("statement", "params", Exception("no_overlapping_staff_appointments"))):
        resp_put_integrity = await async_client.put(
            f"/appointments/{data['appointment'].id}",
            json={"notes": "Trigger integrity error"},
            headers=headers,
        )
        assert resp_put_integrity.status_code == 409

    # 6. Generic IntegrityError in PUT /appointments/{id} (line 423 re-raised -> 500)
    async with AsyncClient(transport=transport_no_raise, base_url="http://test") as safe_client:
        with patch("sqlalchemy.ext.asyncio.AsyncSession.commit", side_effect=IntegrityError("statement", "params", Exception("generic_error"))):
            resp_put_gen = await safe_client.put(
                f"/appointments/{data['appointment'].id}",
                json={"notes": "Trigger generic error"},
                headers=headers,
            )
            assert resp_put_gen.status_code == 500
