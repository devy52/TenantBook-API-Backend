import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt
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
async def setup_auth_test_user():
    unique_suffix = uuid.uuid4().hex[:8]
    async with TestSessionLocal() as session:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Auth Tenant {unique_suffix}",
            slug=f"auth-tenant-{unique_suffix}",
            plan="growth",
            is_active=True,
        )
        session.add(tenant)
        await session.flush()

        active_user = User(
            tenant_id=tenant.id,
            email=f"active_{unique_suffix}@example.com",
            hashed_password=hash_password("SecretPass123!"),
            full_name="Active User",
            role=UserRole.STAFF,
            is_active=True,
        )
        inactive_user = User(
            tenant_id=tenant.id,
            email=f"inactive_{unique_suffix}@example.com",
            hashed_password=hash_password("SecretPass123!"),
            full_name="Inactive User",
            role=UserRole.STAFF,
            is_active=False,
        )
        session.add_all([active_user, inactive_user])
        await session.commit()

        token = create_access_token({"sub": str(active_user.id), "tenant_id": str(tenant.id), "email": active_user.email})

        return {
            "tenant": tenant,
            "active_user": active_user,
            "inactive_user": inactive_user,
            "token": token,
            "unique_suffix": unique_suffix,
        }


@pytest.mark.anyio
async def test_auth_login_failures(async_client: AsyncClient, setup_auth_test_user):
    """
    Test login failure scenarios:
    1. Incorrect password returns 401.
    2. Non-existent email returns 401.
    3. Inactive account returns 401.
    """
    data = setup_auth_test_user
    active_user = data["active_user"]
    inactive_user = data["inactive_user"]

    # 1. Wrong password
    resp1 = await async_client.post(
        "/auth/login",
        json={"email": active_user.email, "password": "WrongPassword!"},
    )
    assert resp1.status_code == 401
    assert "Invalid email or password" in resp1.text

    # 2. Non-existent user
    resp2 = await async_client.post(
        "/auth/login",
        json={"email": "nonexistent@example.com", "password": "AnyPassword123!"},
    )
    assert resp2.status_code == 401

    # 3. Inactive user account
    resp3 = await async_client.post(
        "/auth/login",
        json={"email": inactive_user.email, "password": "SecretPass123!"},
    )
    assert resp3.status_code == 401
    assert "deactivated" in resp3.text.lower() or "inactive" in resp3.text.lower(), f"Unexpected body: {resp3.text}"


@pytest.mark.anyio
async def test_auth_token_edge_cases(async_client: AsyncClient, setup_auth_test_user):
    """
    Test JWT token validation edge cases:
    1. Missing Authorization header returns 401.
    2. Malformed token returns 401.
    3. Expired token returns 401.
    4. Token with invalid secret signature returns 401.
    5. Token missing sub and email claims returns 401.
    6. Token for inactive user returns 401.
    7. Token for non-existent user ID returns 401.
    """
    data = setup_auth_test_user
    active_user = data["active_user"]
    inactive_user = data["inactive_user"]

    # 1. Missing Authorization header
    resp1 = await async_client.get("/auth/me")
    assert resp1.status_code == 401

    # 2. Malformed Bearer token
    resp2 = await async_client.get("/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert resp2.status_code == 401

    # 3. Expired token
    expired_payload = {
        "sub": str(active_user.id),
        "email": active_user.email,
        "exp": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    expired_token = jwt.encode(expired_payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    resp3 = await async_client.get("/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert resp3.status_code == 401

    # 4. Token signed with wrong secret
    wrong_sig_token = jwt.encode({"sub": str(active_user.id), "email": active_user.email}, "wrong-secret-key-123", algorithm="HS256")
    resp4 = await async_client.get("/auth/me", headers={"Authorization": f"Bearer {wrong_sig_token}"})
    assert resp4.status_code == 401

    # 5. Token missing sub/email claim
    no_claim_token = jwt.encode({"random_claim": "abc"}, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    resp5 = await async_client.get("/auth/me", headers={"Authorization": f"Bearer {no_claim_token}"})
    assert resp5.status_code == 401

    # 6. Inactive user token
    inactive_token = create_access_token({"sub": str(inactive_user.id), "email": inactive_user.email})
    resp6 = await async_client.get("/auth/me", headers={"Authorization": f"Bearer {inactive_token}"})
    assert resp6.status_code == 401
    assert "inactive" in resp6.text.lower()

    # 7. Non-existent user ID token
    missing_user_token = create_access_token({"sub": "9999999", "email": "deleted_user@example.com"})
    resp7 = await async_client.get("/auth/me", headers={"Authorization": f"Bearer {missing_user_token}"})
    assert resp7.status_code == 401
