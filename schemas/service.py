from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class ServiceBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=150, examples=["Haircut & Styling"])
    description: Optional[str] = Field(None, max_length=500, examples=["Standard 45-minute haircut"])
    price: Decimal = Field(..., ge=Decimal(0), examples=[Decimal("50.00")])
    duration: int = Field(..., gt=0, examples=[45], description="Duration in minutes")
    is_active: bool = Field(default=True)


class ServiceCreate(ServiceBase):
    tenant_id: UUID


class ServiceUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=150)
    description: Optional[str] = Field(None, max_length=500)
    price: Optional[Decimal] = Field(None, ge=Decimal(0))
    duration: Optional[int] = Field(None, gt=0)
    is_active: Optional[bool] = None


class ServiceResponse(ServiceBase):
    id: int
    tenant_id: UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
