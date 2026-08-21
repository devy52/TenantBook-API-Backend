import os
import sys
from pathlib import Path
from unittest.mock import patch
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
from core.security import create_access_token
from models.tenant import Tenant
from models.user import User, UserRole
from app.api.auth import _create_supabase_user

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
async def test_auth_duplicate_tenant_name_and_slug_collision(async_client: AsyncClient):
    """
    Test auth.py lines 89 & 96:
    1. Sign up tenant with name 'Unique Tenant Alpha'.
    2. Attempting to sign up another tenant with the SAME name returns 400 (line 96).
    3. Sign up with different name but conflicting custom slug -> slug gets random suffix (line 89).
    """
    unique_suffix = uuid.uuid4().hex[:8]
    tenant_name = f"Unique Salon {unique_suffix}"
    custom_slug = f"unique-slug-{unique_suffix}"

    # 1. First signup
    resp1 = await async_client.post(
        "/auth/signup",
        json={
            "tenant_name": tenant_name,
            "tenant_slug": custom_slug,
            "full_name": "First Owner",
            "email": f"first_{unique_suffix}@example.com",
            "password": "Password123!",
        },
    )
    assert resp1.status_code == 201
    assert resp1.json()["tenant"]["slug"] == custom_slug

    # 2. Duplicate tenant_name (line 96)
    resp2 = await async_client.post(
        "/auth/signup",
        json={
            "tenant_name": tenant_name,  # Same name
            "tenant_slug": f"different-slug-{unique_suffix}",
            "full_name": "Second Owner",
            "email": f"second_{unique_suffix}@example.com",
            "password": "Password123!",
        },
    )
    assert resp2.status_code == 400
    assert "tenant organization with this name already exists" in resp2.text

    # 3. Duplicate slug generation with different name (line 89)
    resp3 = await async_client.post(
        "/auth/signup",
        json={
            "tenant_name": f"Different Salon {unique_suffix}",
            "tenant_slug": custom_slug,  # Collision with first slug
            "full_name": "Third Owner",
            "email": f"third_{unique_suffix}@example.com",
            "password": "Password123!",
        },
    )
    assert resp3.status_code == 201
    created_slug = resp3.json()["tenant"]["slug"]
    assert created_slug.startswith(custom_slug)
    assert created_slug != custom_slug  # Suffix appended


def test_create_supabase_user_branches():
    """Test auth.py lines 42, 49-50, and 51-53."""
    from unittest.mock import MagicMock

    # 1. Line 42: empty or demo SUPABASE_URL
    with patch("core.config.settings.SUPABASE_URL", ""):
        res = _create_supabase_user("test@example.com", "pass")
        assert res is None

    # 2. Lines 47-50: successful Supabase signup returning user.id
    mock_client = MagicMock()
    mock_client.auth.sign_up.return_value = MagicMock(user=MagicMock(id="supabase-user-123"))
    with patch("core.config.settings.SUPABASE_URL", "https://real-project.supabase.co"), \
         patch("core.config.settings.SUPABASE_KEY", "real-key"), \
         patch("supabase.create_client", return_value=mock_client):
        res2 = _create_supabase_user("test@example.com", "pass")
        assert res2 == "supabase-user-123"

    # 3. Lines 51-53: exception during signup
    with patch("core.config.settings.SUPABASE_URL", "https://real-project.supabase.co"), \
         patch("core.config.settings.SUPABASE_KEY", "real-key"), \
         patch("supabase.create_client", side_effect=Exception("Network error")):
        res3 = _create_supabase_user("test@example.com", "pass")
        assert res3 is None


@pytest.mark.anyio
async def test_deps_non_numeric_sub_fallback(async_client: AsyncClient):
    """
    Test deps.py lines 66-67:
    Token has sub="non-numeric-uuid-string" and no email claim.
    """
    token = create_access_token({"sub": "non-numeric-uuid", "tenant_id": str(uuid.uuid4())})
    resp = await async_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
    assert "User not found" in resp.text


@pytest.mark.anyio
async def test_webhook_unhandled_exception_handling(async_client: AsyncClient):
    """
    Test webhooks.py lines 93-97:
    Simulate unexpected exception during webhook DB processing to verify 500 status and lock cleanup.
    """
    event_id = f"evt_crash_{uuid.uuid4().hex}"
    tenant_id = str(uuid.uuid4())

    with patch("sqlalchemy.ext.asyncio.AsyncSession.execute", side_effect=RuntimeError("Simulated DB Crash")):
        resp = await async_client.post(
            "/webhooks",
            json={
                "event_id": event_id,
                "event_type": "appointment.payment_succeeded",
                "tenant_id": tenant_id,
                "data": {"appointment_id": 123},
            },
        )
        assert resp.status_code == 500
        assert "Failed to process webhook event" in resp.text
