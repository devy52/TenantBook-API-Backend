from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from models.user import UserRole


class UserBase(BaseModel):
    email: EmailStr = Field(..., description="User's primary login email address", examples=["staff@glowsalon.com"])
    full_name: str = Field(..., min_length=2, max_length=100, description="User's full name", examples=["Jane Doe"])
    role: UserRole = Field(default=UserRole.STAFF, description="Role-based access level", examples=["staff"])


class UserCreate(UserBase):
    tenant_id: UUID = Field(..., description="Tenant organization UUID", examples=["a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"])
    password: str = Field(..., min_length=8, max_length=128, description="Plaintext password to be hashed", examples=["Password123!"])


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=100, description="Updated full name", examples=["Jane Doe"])
    role: Optional[UserRole] = Field(None, description="Updated role level", examples=["admin"])
    is_active: Optional[bool] = Field(None, description="Active status toggle", examples=[True])
    password: Optional[str] = Field(None, min_length=8, max_length=128, description="Updated plaintext password")


class UserResponse(UserBase):
    id: int = Field(..., description="Unique user integer ID", examples=[1])
    tenant_id: UUID = Field(..., description="Tenant organization UUID", examples=["a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"])
    is_active: bool = Field(..., description="Whether the user account is active", examples=[True])
    created_at: datetime = Field(..., description="Account creation timestamp")
    updated_at: datetime = Field(..., description="Account last updated timestamp")
    last_login_at: Optional[datetime] = Field(None, description="Timestamp of last successful authentication")

    model_config = ConfigDict(from_attributes=True)


from schemas.tenant import TenantResponse


# ── Auth Schemas ──────────────────────────────────────────────────────────────
class UserLogin(BaseModel):
    email: EmailStr = Field(..., description="Registered user email", examples=["owner@glowsalon.com"])
    password: str = Field(..., description="User password", examples=["Password123!"])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "owner@glowsalon.com",
                "password": "Password123!",
            }
        }
    )


class UserSignUp(BaseModel):
    email: EmailStr = Field(..., description="Owner's login email address", examples=["owner@newbusiness.com"])
    password: str = Field(..., min_length=8, max_length=128, description="Plaintext password (minimum 8 characters)", examples=["SecurePassword123!"])
    full_name: str = Field(..., min_length=2, max_length=100, description="Owner's full name", examples=["Jane Doe"])
    tenant_name: str = Field(..., min_length=2, max_length=100, description="Name of the new business / tenant organization", examples=["Jane's Hair Studio"])
    tenant_slug: Optional[str] = Field(None, min_length=2, max_length=50, pattern=r"^[a-z0-9-]+$", description="URL-friendly custom slug (auto-generated if omitted)", examples=["janes-hair-studio"])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "owner@newbusiness.com",
                "password": "SecurePassword123!",
                "full_name": "Jane Doe",
                "tenant_name": "Jane's Hair Studio",
                "tenant_slug": "janes-hair-studio",
            }
        }
    )


class SignUpResponse(BaseModel):
    user: UserResponse = Field(..., description="Created owner user details")
    tenant: TenantResponse = Field(..., description="Created tenant organization details")
    access_token: str = Field(..., description="JWT Bearer access token", examples=["eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."])
    token_type: str = Field(default="bearer", description="Token authentication scheme", examples=["bearer"])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "user": {
                    "id": 1,
                    "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
                    "email": "owner@newbusiness.com",
                    "full_name": "Jane Doe",
                    "role": "owner",
                    "is_active": True,
                    "created_at": "2026-08-21T18:00:00Z",
                    "updated_at": "2026-08-21T18:00:00Z",
                },
                "tenant": {
                    "id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
                    "name": "Jane's Hair Studio",
                    "slug": "janes-hair-studio",
                    "plan": "starter",
                    "is_active": True,
                    "created_at": "2026-08-21T18:00:00Z",
                    "updated_at": "2026-08-21T18:00:00Z",
                },
                "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                "token_type": "bearer",
            }
        }
    )


class Token(BaseModel):
    access_token: str = Field(..., description="JWT Bearer access token", examples=["eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."])
    token_type: str = Field(default="bearer", description="Token authentication type", examples=["bearer"])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                "token_type": "bearer",
            }
        }
    )


class TokenPayload(BaseModel):
    sub: Optional[str] = Field(None, description="Subject identifier (user integer ID string)", examples=["1"])
    tenant_id: Optional[UUID] = Field(None, description="Tenant organization UUID", examples=["a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"])
    role: Optional[str] = Field(None, description="User role", examples=["owner"])
