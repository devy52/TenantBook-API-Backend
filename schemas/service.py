from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class ServiceBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=150, description="Name of the bookable service", examples=["Haircut & Styling"])
    description: Optional[str] = Field(None, max_length=500, description="Detailed service description", examples=["Standard 45-minute haircut and wash"])
    price: Decimal = Field(..., ge=Decimal(0), description="Service price in standard currency units", examples=[Decimal("50.00")])
    duration: int = Field(..., gt=0, description="Service duration in minutes", examples=[45])
    is_active: bool = Field(default=True, description="Whether this service is currently available for booking", examples=[True])


class ServiceCreate(ServiceBase):
    tenant_id: Optional[UUID] = Field(None, description="Optional tenant UUID (inferred from JWT context)")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Haircut & Blowdry",
                "description": "Premium 45-minute haircut and blowout",
                "price": 65.00,
                "duration": 45,
                "is_active": True,
            }
        }
    )


class ServiceUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=150, description="Updated service name", examples=["Deluxe Haircut"])
    description: Optional[str] = Field(None, max_length=500, description="Updated service description", examples=["Updated 60-minute styling"])
    price: Optional[Decimal] = Field(None, ge=Decimal(0), description="Updated service price", examples=[Decimal("75.00")])
    duration: Optional[int] = Field(None, gt=0, description="Updated duration in minutes", examples=[60])
    is_active: Optional[bool] = Field(None, description="Toggle active availability status", examples=[True])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Deluxe Haircut & Treatment",
                "price": 75.00,
                "duration": 60,
            }
        }
    )


class ServiceResponse(ServiceBase):
    id: int = Field(..., description="Unique service integer ID", examples=[1])
    tenant_id: UUID = Field(..., description="Tenant organization UUID", examples=["a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"])
    created_at: datetime = Field(..., description="Timestamp when service was created")
    updated_at: datetime = Field(..., description="Timestamp when service was last updated")

    model_config = ConfigDict(from_attributes=True)
