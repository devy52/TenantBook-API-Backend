import os
import sys
from pathlib import Path
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Ensure project root is in sys.path for direct script execution
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from main import app
from core.config import settings
from core.database import get_db
from core.security import hash_password
from models.tenant import Tenant
from models.user import User, UserRole
from models.service import Service

# Use NullPool for tests so asyncpg connections are cleanly scoped to the active event loop
test_engine = create_async_engine(
    settings.DATABASE_URL,
    poolclass=pool.NullPool,
)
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
async def test_health_check(async_client: AsyncClient):
    response = await async_client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["db"] is True


@pytest.mark.anyio
async def test_auth_signup_success(async_client: AsyncClient):
    unique_suffix = uuid.uuid4().hex[:8]
    signup_payload = {
        "email": f"test_owner_{unique_suffix}@example.com",
        "password": "StrongPassword123!",
        "full_name": "Test Owner",
        "tenant_name": f"Test Salon {unique_suffix}",
        "tenant_slug": f"test-salon-{unique_suffix}",
    }

    response = await async_client.post("/auth/signup", json=signup_payload)
    assert response.status_code == 201
    data = response.json()

    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == signup_payload["email"]
    assert data["user"]["role"] == "owner"
    assert data["tenant"]["name"] == signup_payload["tenant_name"]
    assert data["tenant"]["slug"] == signup_payload["tenant_slug"]


@pytest.mark.anyio
async def test_auth_signup_duplicate_email(async_client: AsyncClient):
    unique_suffix = uuid.uuid4().hex[:8]
    signup_payload = {
        "email": f"dup_{unique_suffix}@example.com",
        "password": "StrongPassword123!",
        "full_name": "Duplicate User",
        "tenant_name": f"Dup Tenant {unique_suffix}",
    }

    res1 = await async_client.post("/auth/signup", json=signup_payload)
    assert res1.status_code == 201

    # Attempt to sign up again with same email
    res2 = await async_client.post("/auth/signup", json=signup_payload)
    assert res2.status_code == 400
    assert "already exists" in res2.json()["detail"].lower()


@pytest.mark.anyio
async def test_auth_login_and_me(async_client: AsyncClient):
    unique_suffix = uuid.uuid4().hex[:8]
    email = f"login_user_{unique_suffix}@example.com"
    password = "TestPassword123!"

    # Sign up
    await async_client.post(
        "/auth/signup",
        json={
            "email": email,
            "password": password,
            "full_name": "Login Tester",
            "tenant_name": f"Login Clinic {unique_suffix}",
        },
    )

    # 1. Invalid password
    bad_login = await async_client.post(
        "/auth/login",
        json={"email": email, "password": "WrongPassword!"},
    )
    assert bad_login.status_code == 401

    # 2. Valid password
    good_login = await async_client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    assert good_login.status_code == 200
    token_data = good_login.json()
    token = token_data["access_token"]
    assert token

    # 3. GET /auth/me without token -> 401
    no_auth = await async_client.get("/auth/me")
    assert no_auth.status_code == 401

    # 4. GET /auth/me with invalid token -> 401
    invalid_auth = await async_client.get(
        "/auth/me",
        headers={"Authorization": "Bearer invalid_garbage_token"},
    )
    assert invalid_auth.status_code == 401

    # 5. GET /auth/me with valid token -> 200
    me_res = await async_client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_res.status_code == 200
    me_data = me_res.json()
    assert me_data["email"] == email
    assert me_data["role"] == "owner"


@pytest.mark.anyio
async def test_rbac_service_deletion_and_guard(async_client: AsyncClient):
    unique_suffix = uuid.uuid4().hex[:8]
    owner_email = f"rbac_owner_{unique_suffix}@example.com"
    staff_email = f"rbac_staff_{unique_suffix}@example.com"
    password = "TestPassword123!"

    # 1. Sign up owner (creates tenant)
    signup_res = await async_client.post(
        "/auth/signup",
        json={
            "email": owner_email,
            "password": password,
            "full_name": "RBAC Owner",
            "tenant_name": f"RBAC Studio {unique_suffix}",
        },
    )
    assert signup_res.status_code == 201
    owner_token = signup_res.json()["access_token"]
    tenant_id = uuid.UUID(signup_res.json()["tenant"]["id"])

    # 2. Create a staff user under the same tenant directly in DB
    async with TestSessionLocal() as session:
        staff_user = User(
            tenant_id=tenant_id,
            email=staff_email,
            full_name="RBAC Staff",
            hashed_password=hash_password(password),
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add(staff_user)
        await session.commit()

    # 3. Log in as staff to get staff token
    staff_login_res = await async_client.post(
        "/auth/login",
        json={"email": staff_email, "password": password},
    )
    assert staff_login_res.status_code == 200
    staff_token = staff_login_res.json()["access_token"]

    # 4. Owner creates a service
    create_service_res = await async_client.post(
        "/services",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "tenant_id": str(tenant_id),
            "name": "Luxury Facial",
            "description": "60-min deep cleansing facial",
            "price": "85.00",
            "duration": 60,
            "is_active": True,
        },
    )
    assert create_service_res.status_code == 201
    service_id = create_service_res.json()["id"]

    # 5. Staff attempts to DELETE service -> MUST FAIL WITH 403 FORBIDDEN
    staff_delete_res = await async_client.delete(
        "/services/{}".format(service_id),
        headers={"Authorization": f"Bearer {staff_token}"},
    )
    assert staff_delete_res.status_code == 403
    assert "insufficient privileges" in staff_delete_res.json()["detail"].lower()

    # Verify service still exists
    get_res = await async_client.get(
        "/services/{}".format(service_id),
        headers={"Authorization": f"Bearer {staff_token}"},
    )
    assert get_res.status_code == 200

    # 6. Owner deletes service -> MUST SUCCEED WITH 204 NO CONTENT
    owner_delete_res = await async_client.delete(
        "/services/{}".format(service_id),
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert owner_delete_res.status_code == 204

    # Verify service is gone
    get_after_delete = await async_client.get(
        "/services/{}".format(service_id),
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert get_after_delete.status_code == 404


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([__file__, "-v"]))
