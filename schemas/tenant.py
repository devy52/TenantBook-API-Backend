from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class TenantBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, examples=["Glow Salon"])
    slug: str = Field(..., min_length=2, max_length=50, pattern=r"^[a-z0-9-]+$", examples=["glow-salon"])
    plan: str = Field(default="free", max_length=50, examples=["free", "pro", "enterprise"])


class TenantCreate(TenantBase):
    pass


class TenantUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    plan: Optional[str] = Field(None, max_length=50)
    is_active: Optional[bool] = None


class TenantResponse(TenantBase):
    id: UUID
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
