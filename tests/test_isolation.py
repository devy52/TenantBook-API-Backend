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
async def setup_two_tenants():
    """Helper fixture to create two completely isolated tenants with owners and services."""
    unique_a = uuid.uuid4().hex[:8]
    unique_b = uuid.uuid4().hex[:8]

    async with TestSessionLocal() as session:
        tenant_a = Tenant(
            id=uuid.uuid4(),
            name=f"Tenant Alpha {unique_a}",
            slug=f"tenant-alpha-{unique_a}",
            plan="growth",
            is_active=True,
        )
        tenant_b = Tenant(
            id=uuid.uuid4(),
            name=f"Tenant Beta {unique_b}",
            slug=f"tenant-beta-{unique_b}",
            plan="pro",
            is_active=True,
        )
        session.add_all([tenant_a, tenant_b])
        await session.flush()

        owner_a = User(
            tenant_id=tenant_a.id,
            email=f"owner_a_{unique_a}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Owner Alpha",
            role=UserRole.OWNER,
            is_active=True,
        )
        owner_b = User(
            tenant_id=tenant_b.id,
            email=f"owner_b_{unique_b}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Owner Beta",
            role=UserRole.OWNER,
            is_active=True,
        )
        session.add_all([owner_a, owner_b])
        await session.flush()

        service_a = Service(
            tenant_id=tenant_a.id,
            name="Alpha Service",
            price=Decimal("100.00"),
            duration=60,
            is_active=True,
        )
        service_b = Service(
            tenant_id=tenant_b.id,
            name="Beta Service",
            price=Decimal("200.00"),
            duration=45,
            is_active=True,
        )
        session.add_all([service_a, service_b])
        await session.flush()

        client_a = Client(
            tenant_id=tenant_a.id,
            name="Alpha Client",
            email=f"client_a_{unique_a}@example.com",
        )
        client_b = Client(
            tenant_id=tenant_b.id,
            name="Beta Client",
            email=f"client_b_{unique_b}@example.com",
        )
        session.add_all([client_a, client_b])
        await session.flush()

        start_time = datetime.now(timezone.utc) + timedelta(days=5)
        appointment_a = Appointment(
            tenant_id=tenant_a.id,
            client_id=client_a.id,
            service_id=service_a.id,
            user_id=owner_a.id,
            start_time=start_time,
            end_time=start_time + timedelta(hours=1),
            status=AppointmentStatus.CONFIRMED,
            notes="Alpha private notes",
        )
        appointment_b = Appointment(
            tenant_id=tenant_b.id,
            client_id=client_b.id,
            service_id=service_b.id,
            user_id=owner_b.id,
            start_time=start_time,
            end_time=start_time + timedelta(hours=1),
            status=AppointmentStatus.CONFIRMED,
            notes="Beta private notes",
        )
        session.add_all([appointment_a, appointment_b])
        await session.commit()

        token_a = create_access_token({"sub": str(owner_a.id), "tenant_id": str(tenant_a.id), "email": owner_a.email})
        token_b = create_access_token({"sub": str(owner_b.id), "tenant_id": str(tenant_b.id), "email": owner_b.email})

        return {
            "tenant_a": tenant_a,
            "tenant_b": tenant_b,
            "owner_a": owner_a,
            "owner_b": owner_b,
            "client_a": client_a,
            "client_b": client_b,
            "service_a": service_a,
            "service_b": service_b,
            "appointment_a": appointment_a,
            "appointment_b": appointment_b,
            "token_a": token_a,
            "token_b": token_b,
        }


@pytest.mark.anyio
async def test_service_multi_tenant_isolation(async_client: AsyncClient, setup_two_tenants):
    """
    Verify strict service isolation between tenants:
    1. Tenant A listing returns only Alpha Service (Beta Service excluded).
    2. Tenant A attempting GET /services/{id_b} returns 404.
    3. Tenant A attempting PUT /services/{id_b} returns 404.
    4. Tenant A attempting DELETE /services/{id_b} returns 404.
    """
    data = setup_two_tenants
    headers_a = {"Authorization": f"Bearer {data['token_a']}"}
    service_b_id = data["service_b"].id

    # 1. Listing isolation
    list_resp = await async_client.get("/services", headers=headers_a)
    assert list_resp.status_code == 200
    services = list_resp.json()
    service_ids = [s["id"] for s in services]
    assert data["service_a"].id in service_ids
    assert service_b_id not in service_ids

    # 2. Direct GET isolation
    get_resp = await async_client.get(f"/services/{service_b_id}", headers=headers_a)
    assert get_resp.status_code == 404

    # 3. Direct PUT isolation
    put_resp = await async_client.put(
        f"/services/{service_b_id}",
        json={"name": "Hacked Service Name"},
        headers=headers_a,
    )
    assert put_resp.status_code == 404

    # 4. Direct DELETE isolation
    del_resp = await async_client.delete(f"/services/{service_b_id}", headers=headers_a)
    assert del_resp.status_code == 404


@pytest.mark.anyio
async def test_appointment_multi_tenant_isolation(async_client: AsyncClient, setup_two_tenants):
    """
    Verify strict appointment isolation between tenants:
    1. Tenant A listing returns only Alpha appointment (Beta excluded).
    2. Tenant A attempting GET /appointments/{id_b} returns 404.
    3. Tenant A attempting PUT /appointments/{id_b} returns 404.
    4. Tenant A attempting DELETE /appointments/{id_b} returns 404.
    """
    data = setup_two_tenants
    headers_a = {"Authorization": f"Bearer {data['token_a']}"}
    app_b_id = data["appointment_b"].id

    # 1. Listing isolation
    list_resp = await async_client.get("/appointments", headers=headers_a)
    assert list_resp.status_code == 200
    apps = list_resp.json()
    app_ids = [a["id"] for a in apps]
    assert data["appointment_a"].id in app_ids
    assert app_b_id not in app_ids

    # 2. Detail GET isolation
    get_resp = await async_client.get(f"/appointments/{app_b_id}", headers=headers_a)
    assert get_resp.status_code == 404

    # 3. PUT isolation
    put_resp = await async_client.put(
        f"/appointments/{app_b_id}",
        json={"notes": "Tampered notes"},
        headers=headers_a,
    )
    assert put_resp.status_code == 404

    # 4. DELETE isolation
    del_resp = await async_client.delete(f"/appointments/{app_b_id}", headers=headers_a)
    assert del_resp.status_code == 404


@pytest.mark.anyio
async def test_cross_tenant_resource_booking_rejected(async_client: AsyncClient, setup_two_tenants):
    """
    Verify that an authenticated user in Tenant A cannot book an appointment
    referencing Tenant B's service or staff user.
    """
    data = setup_two_tenants
    headers_a = {"Authorization": f"Bearer {data['token_a']}"}

    # Attempt to book using Tenant B's service
    start_time = datetime.now(timezone.utc) + timedelta(days=6)
    bad_payload = {
        "client_id": data["client_a"].id,
        "service_id": data["service_b"].id,  # Belongs to Tenant B
        "user_id": data["owner_a"].id,
        "start_time": start_time.isoformat(),
        "end_time": (start_time + timedelta(hours=1)).isoformat(),
        "status": "confirmed",
    }
    resp = await async_client.post("/appointments", json=bad_payload, headers=headers_a)
    assert resp.status_code == 404
    assert "Service with id" in resp.text
