from datetime import timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from core.database import get_db
from models.appointment import Appointment, AppointmentStatus
from models.client import Client
from models.service import Service
from models.user import User
from schemas.appointment import (
    AppointmentCreate,
    AppointmentResponse,
    AppointmentDetailResponse,
    AppointmentUpdate,
)
from tasks.reminders import send_reminder

router = APIRouter(prefix="/appointments", tags=["appointments"])


@router.post(
    "",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new appointment and schedule reminder",
)
async def create_appointment(
    appointment_in: AppointmentCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new appointment under the current tenant.
    Dispatches a scheduled Celery reminder task configured for 24 hours prior to appointment start time:
    `send_reminder.apply_async(args=[appointment.id], eta=appointment.start_time - timedelta(hours=24))`
    """
    tenant_id = current_user.tenant_id

    # 1. Validate that client exists and belongs to this tenant
    client_res = await db.execute(
        select(Client).where(Client.id == appointment_in.client_id, Client.tenant_id == tenant_id)
    )
    client = client_res.scalar_one_or_none()
    if not client:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Client with id {appointment_in.client_id} not found in this tenant",
        )

    # 2. Validate that service exists and belongs to this tenant
    service_res = await db.execute(
        select(Service).where(Service.id == appointment_in.service_id, Service.tenant_id == tenant_id)
    )
    service = service_res.scalar_one_or_none()
    if not service:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Service with id {appointment_in.service_id} not found in this tenant",
        )

    # 3. Validate that assigned staff member exists and belongs to this tenant
    staff_res = await db.execute(
        select(User).where(User.id == appointment_in.user_id, User.tenant_id == tenant_id)
    )
    staff = staff_res.scalar_one_or_none()
    if not staff:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Staff user with id {appointment_in.user_id} not found in this tenant",
        )

    # 4. Create and persist appointment record
    appointment = Appointment(
        tenant_id=tenant_id,
        client_id=appointment_in.client_id,
        service_id=appointment_in.service_id,
        user_id=appointment_in.user_id,
        start_time=appointment_in.start_time,
        end_time=appointment_in.end_time,
        status=appointment_in.status,
        notes=appointment_in.notes,
    )
    db.add(appointment)
    await db.commit()
    await db.refresh(appointment)

    # 5. Schedule Celery reminder task 24 hours prior to appointment start time
    reminder_eta = appointment.start_time - timedelta(hours=24)
    send_reminder.apply_async(args=[appointment.id], eta=reminder_eta)  # type: ignore

    return appointment


@router.get(
    "",
    response_model=List[AppointmentResponse],
    summary="List all appointments for the current tenant",
)
async def list_appointments(
    status_filter: Optional[AppointmentStatus] = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieve all appointments for the current tenant, with optional status filter.
    """
    stmt = (
        select(Appointment)
        .where(Appointment.tenant_id == current_user.tenant_id)
        .order_by(Appointment.start_time.asc())
    )
    if status_filter:
        stmt = stmt.where(Appointment.status == status_filter)

    result = await db.execute(stmt)
    return result.scalars().all()


@router.get(
    "/{appointment_id}",
    response_model=AppointmentDetailResponse,
    summary="Get appointment details by ID",
)
async def get_appointment(
    appointment_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieve full appointment details including client, service, and assigned staff member.
    """
    stmt = (
        select(Appointment)
        .options(
            selectinload(Appointment.client),
            selectinload(Appointment.service),
            selectinload(Appointment.user),
        )
        .where(
            Appointment.id == appointment_id,
            Appointment.tenant_id == current_user.tenant_id,
        )
    )
    result = await db.execute(stmt)
    appointment = result.scalar_one_or_none()
    if not appointment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found",
        )
    return appointment


@router.put(
    "/{appointment_id}",
    response_model=AppointmentResponse,
    summary="Update an existing appointment",
)
async def update_appointment(
    appointment_id: int,
    appointment_in: AppointmentUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Update appointment fields (e.g. status, schedule time, notes, service, staff).
    """
    stmt = select(Appointment).where(
        Appointment.id == appointment_id,
        Appointment.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    appointment = result.scalar_one_or_none()
    if not appointment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found",
        )

    update_data = appointment_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(appointment, field, value)

    await db.commit()
    await db.refresh(appointment)
    return appointment


@router.delete(
    "/{appointment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an appointment",
)
async def delete_appointment(
    appointment_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Delete an appointment belonging to the current tenant.
    """
    stmt = select(Appointment).where(
        Appointment.id == appointment_id,
        Appointment.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    appointment = result.scalar_one_or_none()
    if not appointment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found",
        )

    await db.delete(appointment)
    await db.commit()
    return None
