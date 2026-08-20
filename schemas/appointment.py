from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, EmailStr

from models.appointment import AppointmentStatus
from schemas.client import ClientResponse
from schemas.service import ServiceResponse
from schemas.user import UserResponse


class AppointmentBase(BaseModel):
    client_id: int
    service_id: int
    user_id: int = Field(..., description="Staff member assigned to the appointment")
    start_time: datetime
    end_time: datetime
    notes: Optional[str] = Field(None, max_length=500)


class AppointmentCreate(AppointmentBase):
    tenant_id: Optional[UUID] = None
    status: AppointmentStatus = Field(default=AppointmentStatus.PENDING)


class PublicAppointmentCreate(BaseModel):
    tenant_id: UUID
    service_id: int
    user_id: int = Field(..., description="Staff member assigned to the appointment")
    client_name: str = Field(..., min_length=1, max_length=100)
    client_email: EmailStr
    client_phone: Optional[str] = Field(None, max_length=20)
    start_time: datetime
    end_time: Optional[datetime] = None
    notes: Optional[str] = Field(None, max_length=500)


class AppointmentUpdate(BaseModel):
    service_id: Optional[int] = None
    user_id: Optional[int] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    status: Optional[AppointmentStatus] = None
    notes: Optional[str] = Field(None, max_length=500)


class AppointmentResponse(AppointmentBase):
    id: int
    tenant_id: UUID
    status: AppointmentStatus
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AppointmentDetailResponse(AppointmentResponse):
    client: Optional[ClientResponse] = None
    service: Optional[ServiceResponse] = None
    user: Optional[UserResponse] = None

    model_config = ConfigDict(from_attributes=True)
