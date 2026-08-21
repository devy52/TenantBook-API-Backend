from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, EmailStr

from models.appointment import AppointmentStatus
from schemas.client import ClientResponse
from schemas.service import ServiceResponse
from schemas.user import UserResponse


class AppointmentBase(BaseModel):
    client_id: int = Field(..., description="ID of the customer / client", examples=[1])
    service_id: int = Field(..., description="ID of the service to be rendered", examples=[1])
    user_id: int = Field(..., description="ID of the staff member assigned to the appointment", examples=[2])
    start_time: datetime = Field(..., description="UTC appointment start time", examples=["2026-08-25T10:00:00Z"])
    end_time: datetime = Field(..., description="UTC appointment end time", examples=["2026-08-25T10:45:00Z"])
    notes: Optional[str] = Field(None, max_length=500, description="Optional appointment notes or special requests", examples=["First-time customer"])


class AppointmentCreate(AppointmentBase):
    tenant_id: Optional[UUID] = Field(None, description="Optional tenant UUID (inferred from JWT context)")
    status: AppointmentStatus = Field(default=AppointmentStatus.PENDING, description="Initial appointment status", examples=["pending"])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "client_id": 1,
                "service_id": 1,
                "user_id": 2,
                "start_time": "2026-08-25T10:00:00Z",
                "end_time": "2026-08-25T10:45:00Z",
                "status": "confirmed",
                "notes": "VIP client consultation",
            }
        }
    )


class PublicAppointmentCreate(BaseModel):
    tenant_id: UUID = Field(..., description="Target tenant organization UUID", examples=["a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"])
    service_id: int = Field(..., description="ID of the selected service", examples=[1])
    user_id: int = Field(..., description="ID of the selected staff member", examples=[2])
    client_name: str = Field(..., min_length=1, max_length=100, description="Customer full name", examples=["Emma Watson"])
    client_email: EmailStr = Field(..., description="Customer contact email", examples=["emma@example.com"])
    client_phone: Optional[str] = Field(None, max_length=20, description="Customer contact phone number", examples=["+1-555-0199"])
    start_time: datetime = Field(..., description="Requested UTC booking start time", examples=["2026-08-25T14:00:00Z"])
    end_time: Optional[datetime] = Field(None, description="Optional end time (auto-calculated from service duration if omitted)", examples=["2026-08-25T14:45:00Z"])
    notes: Optional[str] = Field(None, max_length=500, description="Customer booking notes", examples=["Prefers quiet session"])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
                "service_id": 1,
                "user_id": 2,
                "client_name": "Emma Watson",
                "client_email": "emma@example.com",
                "client_phone": "+1-555-0199",
                "start_time": "2026-08-25T14:00:00Z",
                "notes": "Prefers quiet session",
            }
        }
    )


class AppointmentUpdate(BaseModel):
    service_id: Optional[int] = Field(None, description="Updated service ID", examples=[1])
    user_id: Optional[int] = Field(None, description="Reassigned staff member user ID", examples=[2])
    start_time: Optional[datetime] = Field(None, description="Rescheduled UTC start time", examples=["2026-08-25T15:00:00Z"])
    end_time: Optional[datetime] = Field(None, description="Rescheduled UTC end time", examples=["2026-08-25T15:45:00Z"])
    status: Optional[AppointmentStatus] = Field(None, description="Updated appointment lifecycle status", examples=["confirmed"])
    notes: Optional[str] = Field(None, max_length=500, description="Updated notes", examples=["Rescheduled upon customer request"])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "confirmed",
                "notes": "Confirmed after deposit payment",
            }
        }
    )


class AppointmentResponse(AppointmentBase):
    id: int = Field(..., description="Unique appointment integer ID", examples=[101])
    tenant_id: UUID = Field(..., description="Tenant organization UUID", examples=["a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"])
    status: AppointmentStatus = Field(..., description="Current status of the appointment", examples=["confirmed"])
    created_at: datetime = Field(..., description="Timestamp when record was created")
    updated_at: datetime = Field(..., description="Timestamp when record was last updated")

    model_config = ConfigDict(from_attributes=True)


class AppointmentDetailResponse(AppointmentResponse):
    client: Optional[ClientResponse] = Field(None, description="Eager-loaded customer details")
    service: Optional[ServiceResponse] = Field(None, description="Eager-loaded service details")
    user: Optional[UserResponse] = Field(None, description="Eager-loaded staff user details")

    model_config = ConfigDict(from_attributes=True)
