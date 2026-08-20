from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ClientBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, examples=["John Smith"])
    email: Optional[EmailStr] = Field(None, examples=["john@example.com"])
    phone: Optional[str] = Field(None, max_length=20, examples=["+1234567890"])


class ClientCreate(ClientBase):
    tenant_id: UUID


class ClientUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(None, max_length=20)


class ClientResponse(ClientBase):
    id: int
    tenant_id: UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
