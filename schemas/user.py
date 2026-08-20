from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from models.user import UserRole


class UserBase(BaseModel):
    email: EmailStr = Field(..., examples=["staff@glowsalon.com"])
    full_name: str = Field(..., min_length=2, max_length=100, examples=["Jane Doe"])
    role: UserRole = Field(default=UserRole.STAFF)


class UserCreate(UserBase):
    tenant_id: UUID
    password: str = Field(..., min_length=8, max_length=128, description="Plaintext password to be hashed")


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=100)
    role: Optional[UserRole] = None
    is_active: Optional[bool] = None
    password: Optional[str] = Field(None, min_length=8, max_length=128)


class UserResponse(UserBase):
    id: int
    tenant_id: UUID
    is_active: bool
    created_at: datetime
    updated_at: datetime
    last_login_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


from schemas.tenant import TenantResponse


# ── Auth Schemas ──────────────────────────────────────────────────────────────
class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserSignUp(BaseModel):
    email: EmailStr = Field(..., examples=["owner@newbusiness.com"])
    password: str = Field(..., min_length=8, max_length=128, description="Plaintext password (min 8 chars)")
    full_name: str = Field(..., min_length=2, max_length=100, examples=["Jane Doe"])
    tenant_name: str = Field(..., min_length=2, max_length=100, examples=["Jane's Hair Studio"])
    tenant_slug: Optional[str] = Field(None, min_length=2, max_length=50, pattern=r"^[a-z0-9-]+$", examples=["janes-hair-studio"])


class SignUpResponse(BaseModel):
    user: UserResponse
    tenant: TenantResponse
    access_token: str
    token_type: str = "bearer"


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenPayload(BaseModel):
    sub: Optional[str] = None
    tenant_id: Optional[UUID] = None
    role: Optional[str] = None

