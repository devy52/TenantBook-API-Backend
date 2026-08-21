import os
import sys
from pathlib import Path
from decimal import Decimal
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
from models.service import Service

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
async def setup_services_test_data():
    """Create tenant with OWNER, ADMIN, and STAFF users."""
    unique_suffix = uuid.uuid4().hex[:8]
    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Services Salon {unique_suffix}",
            slug=f"services-salon-{unique_suffix}",
            plan="growth",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        owner = User(
            tenant_id=tenant.id,
            email=f"owner_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Salon Owner",
            role=UserRole.OWNER,
            is_active=True,
        )
        admin = User(
            tenant_id=tenant.id,
            email=f"admin_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Salon Admin",
            role=UserRole.ADMIN,
            is_active=True,
        )
        staff = User(
            tenant_id=tenant.id,
            email=f"staff_{unique_suffix}@example.com",
            hashed_password=hash_password("Password123!"),
            full_name="Salon Staff",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add_all([owner, admin, staff])
        await session.commit()

        owner_token = create_access_token({"sub": str(owner.id), "tenant_id": str(tenant.id), "email": owner.email})
        admin_token = create_access_token({"sub": str(admin.id), "tenant_id": str(tenant.id), "email": admin.email})
        staff_token = create_access_token({"sub": str(staff.id), "tenant_id": str(tenant.id), "email": staff.email})

        return {
            "tenant": tenant,
            "owner": owner,
            "admin": admin,
            "staff": staff,
            "owner_token": owner_token,
            "admin_token": admin_token,
            "staff_token": staff_token,
        }


@pytest.mark.anyio
async def test_services_crud_full_lifecycle(async_client: AsyncClient, setup_services_test_data):
    """
    Test complete lifecycle of services:
    - Create service as Owner
    - Create service as Admin
    - Staff forbidden from creating
    - List services
    - Get single service by ID
    - Update service fields as Admin
    - Staff forbidden from updating
    - Staff forbidden from deleting
    - Delete service as Owner
    - 404 for non-existent service
    """
    data = setup_services_test_data
    owner_headers = {"Authorization": f"Bearer {data['owner_token']}"}
    admin_headers = {"Authorization": f"Bearer {data['admin_token']}"}
    staff_headers = {"Authorization": f"Bearer {data['staff_token']}"}

    # 1. Staff forbidden from creating service (403)
    resp_staff_create = await async_client.post(
        "/services",
        json={
            "tenant_id": str(data["tenant"].id),
            "name": "Staff Cut",
            "price": 25.0,
            "duration": 30,
        },
        headers=staff_headers,
    )
    assert resp_staff_create.status_code == 403

    # 2. Owner creates service (201)
    resp_owner_create = await async_client.post(
        "/services",
        json={
            "tenant_id": str(data["tenant"].id),
            "name": "Deluxe Haircut",
            "description": "Full styling and shampoo",
            "price": 85.00,
            "duration": 45,
            "is_active": True,
        },
        headers=owner_headers,
    )
    assert resp_owner_create.status_code == 201
    service1 = resp_owner_create.json()
    assert service1["name"] == "Deluxe Haircut"
    assert service1["price"] == "85.00"
    service1_id = service1["id"]

    # 3. Admin creates service (201)
    resp_admin_create = await async_client.post(
        "/services",
        json={
            "tenant_id": str(data["tenant"].id),
            "name": "Beard Trim",
            "description": "Precision razor beard trim",
            "price": 30.00,
            "duration": 20,
            "is_active": True,
        },
        headers=admin_headers,
    )
    assert resp_admin_create.status_code == 201
    service2_id = resp_admin_create.json()["id"]

    # 4. List services (Staff, Admin, Owner can all read)
    list_resp = await async_client.get("/services", headers=staff_headers)
    assert list_resp.status_code == 200
    services = list_resp.json()
    assert len(services) >= 2

    # 5. Get service by ID
    get_resp = await async_client.get(f"/services/{service1_id}", headers=staff_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == service1_id

    # 6. Get non-existent service by ID (404)
    get_404 = await async_client.get("/services/999999", headers=owner_headers)
    assert get_404.status_code == 404

    # 7. Staff forbidden from updating (403)
    put_staff = await async_client.put(
        f"/services/{service1_id}",
        json={"price": 95.00},
        headers=staff_headers,
    )
    assert put_staff.status_code == 403

    # 8. Admin updates service (200)
    put_admin = await async_client.put(
        f"/services/{service1_id}",
        json={"price": 95.00, "description": "Updated description"},
        headers=admin_headers,
    )
    assert put_admin.status_code == 200
    assert put_admin.json()["price"] == "95.00"
    assert put_admin.json()["description"] == "Updated description"

    # 9. Update non-existent service (404)
    put_404 = await async_client.put(
        "/services/999999",
        json={"price": 100.00},
        headers=admin_headers,
    )
    assert put_404.status_code == 404

    # 10. Admin forbidden from deleting service (Only Owner allowed) (403)
    del_admin = await async_client.delete(f"/services/{service2_id}", headers=admin_headers)
    assert del_admin.status_code == 403

    # 11. Owner deletes service (204)
    del_owner = await async_client.delete(f"/services/{service2_id}", headers=owner_headers)
    assert del_owner.status_code == 204

    # 12. Delete non-existent service (404)
    del_404 = await async_client.delete("/services/999999", headers=owner_headers)
    assert del_404.status_code == 404
