import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from core.config import settings
from core.database import get_db
from core.security import create_access_token, hash_password, verify_password
from models.tenant import Tenant
from models.user import User, UserRole
from schemas.common import ErrorResponse
from schemas.tenant import TenantResponse
from schemas.user import SignUpResponse, Token, UserLogin, UserResponse, UserSignUp

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _slugify(text: str) -> str:
    """Convert text to a clean URL-friendly slug."""
    text = text.lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return slug or "tenant"


def _create_supabase_user(email: str, password: str) -> Optional[str]:
    """
    Attempt to create user in Supabase Auth if credentials are configured.
    Returns Supabase user ID if successful, else None.
    """
    if (
        not settings.SUPABASE_URL
        or not settings.SUPABASE_KEY
        or "your-project" in settings.SUPABASE_URL
    ):
        return None

    try:
        from supabase import create_client

        client = create_client(settings.SUPABASE_URL, settings.SUPABASE_KEY)
        response = client.auth.sign_up({"email": email, "password": password})
        if response and response.user:
            return response.user.id
    except Exception as exc:
        logger.warning(f"Could not create Supabase Auth user: {exc}")
    return None


@router.post(
    "/signup",
    response_model=SignUpResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new tenant organization and owner",
    description="Transactionally provisions a new Tenant record and an Owner User account. Returns user profile, tenant details, and an authenticated JWT Bearer token.",
    responses={
        201: {"description": "Tenant and owner successfully created", "model": SignUpResponse},
        400: {"description": "Email or tenant name already exists", "model": ErrorResponse},
        422: {"description": "Request validation failure", "model": ErrorResponse},
    },
)
async def signup(
    signup_data: UserSignUp,
    db: AsyncSession = Depends(get_db),
):
    """
    Register a new tenant organization and owner user transactionally.
    If Supabase is configured, creates a Supabase Auth user as well.
    """
    # 1. Check if email already exists
    existing_user = await db.execute(select(User).where(User.email == signup_data.email))
    if existing_user.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email already exists",
        )

    # 2. Determine and validate tenant slug
    slug = (
        signup_data.tenant_slug.strip().lower()
        if signup_data.tenant_slug
        else _slugify(signup_data.tenant_name)
    )

    # Ensure slug uniqueness
    existing_slug = await db.execute(select(Tenant).where(Tenant.slug == slug))
    if existing_slug.scalar_one_or_none():
        # If derived slug exists, append random suffix
        slug = f"{slug}-{uuid.uuid4().hex[:6]}"

    # Check tenant name uniqueness
    existing_tenant_name = await db.execute(
        select(Tenant).where(Tenant.name == signup_data.tenant_name)
    )
    if existing_tenant_name.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A tenant organization with this name already exists",
        )

    # 3. Create user in Supabase Auth if configured
    _create_supabase_user(signup_data.email, signup_data.password)

    # 4. Transactionally create local Tenant and Owner User
    tenant = Tenant(
        id=uuid.uuid4(),
        name=signup_data.tenant_name,
        slug=slug,
        plan="free",
        is_active=True,
    )
    db.add(tenant)
    await db.flush()

    hashed_pwd = hash_password(signup_data.password)
    user = User(
        tenant_id=tenant.id,
        email=signup_data.email,
        full_name=signup_data.full_name,
        hashed_password=hashed_pwd,
        role=UserRole.OWNER,
        is_active=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    await db.refresh(tenant)

    # 5. Issue JWT access token
    token = create_access_token(
        data={
            "sub": str(user.id),
            "email": user.email,
            "tenant_id": str(tenant.id),
            "role": user.role.value,
        }
    )

    return SignUpResponse(
        user=UserResponse.model_validate(user),
        tenant=TenantResponse.model_validate(tenant),
        access_token=token,
        token_type="bearer",
    )


@router.post(
    "/login",
    response_model=Token,
    summary="Authenticate user and issue JWT token",
    description="Verifies user credentials (email & password), verifies account active status, records login timestamp, and issues a signed JWT Bearer token with embedded tenant context.",
    responses={
        200: {"description": "Successfully authenticated", "model": Token},
        401: {"description": "Invalid credentials or deactivated account", "model": ErrorResponse},
        422: {"description": "Request validation failure", "model": ErrorResponse},
    },
)
async def login(
    login_data: UserLogin,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticate user via email and password, returning a JWT token with tenant context.
    """
    stmt = select(User).where(User.email == login_data.email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user or not verify_password(login_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is deactivated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()

    token = create_access_token(
        data={
            "sub": str(user.id),
            "email": user.email,
            "tenant_id": str(user.tenant_id),
            "role": user.role.value,
        }
    )

    return Token(access_token=token, token_type="bearer")


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current authenticated user profile",
    description="Decodes the JWT Bearer token and returns the current user profile, role, and tenant organization association.",
    responses={
        200: {"description": "Authenticated user profile", "model": UserResponse},
        401: {"description": "Missing, invalid, or expired JWT token", "model": ErrorResponse},
    },
)
async def get_me(current_user: User = Depends(get_current_user)):
    """
    Return the profile of the current authenticated user.
    """
    return current_user
