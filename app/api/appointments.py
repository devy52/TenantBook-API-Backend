import uuid
from datetime import datetime, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.api.deps import get_current_user
from core.database import get_db
from core.exceptions import ConflictError, NotFoundError, RateLimitExceededError, ValidationError
from core.rate_limiter import TokenBucketRateLimiter
from models.tenant import Tenant
from models.appointment import Appointment, AppointmentStatus
from models.client import Client
from models.service import Service
from models.user import User
from schemas.common import ErrorResponse
from schemas.appointment import (
    AppointmentCreate,
    PublicAppointmentCreate,
    AppointmentResponse,
    AppointmentDetailResponse,
    AppointmentUpdate,
)
from tasks.reminders import send_reminder

router = APIRouter(prefix="/appointments", tags=["appointments"])
booking_rate_limiter = TokenBucketRateLimiter()


def get_booking_rate_limiter() -> TokenBucketRateLimiter:
    return booking_rate_limiter


async def check_staff_overlap(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: int,
    start_time: datetime,
    end_time: datetime,
    exclude_appointment_id: Optional[int] = None,
) -> None:
    """
    Service-layer overlap check.
    Ensures the requested staff member (user_id) has no active appointments that overlap with [start_time, end_time).
    Two intervals [A_start, A_end) and [B_start, B_end) overlap if and only if:
    A_start < B_end AND A_end > B_start
    """
    if start_time >= end_time:
        raise ValidationError(
            message="Appointment start_time must be earlier than end_time.",
            details={"start_time": str(start_time), "end_time": str(end_time)},
        )

    stmt = select(Appointment).where(
        Appointment.tenant_id == tenant_id,
        Appointment.user_id == user_id,
        Appointment.status.not_in([AppointmentStatus.CANCELLED, AppointmentStatus.RESCHEDULED]),
        Appointment.start_time < end_time,
        Appointment.end_time > start_time,
    )
    if exclude_appointment_id is not None:
        stmt = stmt.where(Appointment.id != exclude_appointment_id)

    res = await db.execute(stmt)
    conflicting = res.scalar_one_or_none()
    if conflicting:
        raise ConflictError(
            message="Staff member is already booked during this time window.",
            details={
                "user_id": user_id,
                "requested_start": str(start_time),
                "requested_end": str(end_time),
                "conflicting_appointment_id": conflicting.id,
                "conflicting_start": str(conflicting.start_time),
                "conflicting_end": str(conflicting.end_time),
            },
        )


@router.post(
    "/public",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Public customer booking with rate limiting & double-booking prevention",
    description="Public customer-facing booking endpoint. Rate-limited via Redis Token Bucket per tenant. Enforces service-layer staff overlap checking and PostgreSQL GiST exclusion constraint defense-in-depth. Automatically creates or updates customer records and dispatches a Celery reminder task.",
    responses={
        201: {"description": "Appointment successfully booked", "model": AppointmentResponse},
        404: {"description": "Tenant, service, or staff not found", "model": ErrorResponse},
        409: {"description": "Double-booking detected (Staff already booked)", "model": ErrorResponse},
        422: {"description": "Validation error or inverted time bounds", "model": ErrorResponse},
        429: {"description": "Rate limit exceeded (Token bucket capacity exhausted)", "model": ErrorResponse},
    },
)
async def public_book_appointment(
    booking_in: PublicAppointmentCreate,
    db: AsyncSession = Depends(get_db),
    limiter: TokenBucketRateLimiter = Depends(get_booking_rate_limiter),
):
    """
    Public customer booking endpoint.
    Protected by an atomic Redis token-bucket rate limiter keyed by `tenant_id`.
    If rate limit is exceeded, responds with HTTP 429 Too Many Requests and Retry-After headers.
    Enforces service-layer staff overlap check and DB-level EXCLUDE USING gist defense-in-depth.
    """
    # 1. Enforce Token Bucket Rate Limit per tenant_id
    rate_res = limiter.check_rate_limit(tenant_id=booking_in.tenant_id)
    if not rate_res.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded for tenant {booking_in.tenant_id}. Try again in {rate_res.retry_after:.2f}s",
            headers={
                "Retry-After": str(max(1, int(rate_res.retry_after))),
                "X-RateLimit-Limit": str(rate_res.capacity),
                "X-RateLimit-Remaining": str(int(rate_res.remaining)),
            },
        )

    # 2. Validate tenant existence and active status
    tenant_res = await db.execute(
        select(Tenant).where(Tenant.id == booking_in.tenant_id, Tenant.is_active == True)
    )
    tenant = tenant_res.scalar_one_or_none()
    if not tenant:
        raise NotFoundError(message="Tenant organization not found or inactive")

    # 3. Validate service existence and active status
    service_res = await db.execute(
        select(Service).where(
            Service.id == booking_in.service_id,
            Service.tenant_id == booking_in.tenant_id,
            Service.is_active == True,
        )
    )
    service = service_res.scalar_one_or_none()
    if not service:
        raise NotFoundError(message="Service not found or inactive")

    # 4. Validate staff user existence and tenant association
    staff_res = await db.execute(
        select(User).where(
            User.id == booking_in.user_id,
            User.tenant_id == booking_in.tenant_id,
            User.is_active == True,
        )
    )
    staff = staff_res.scalar_one_or_none()
    if not staff:
        raise NotFoundError(message="Assigned staff member not found or inactive")

    # 5. Compute end_time if not provided based on service duration
    start_time = booking_in.start_time
    end_time = booking_in.end_time or (start_time + timedelta(minutes=service.duration))

    # 6. Service-layer Overlap Check
    await check_staff_overlap(
        db=db,
        tenant_id=booking_in.tenant_id,
        user_id=booking_in.user_id,
        start_time=start_time,
        end_time=end_time,
    )

    # 7. Find or create client for this tenant
    client_res = await db.execute(
        select(Client).where(
            Client.tenant_id == booking_in.tenant_id,
            Client.email == booking_in.client_email,
        )
    )
    client = client_res.scalar_one_or_none()
    if not client:
        client = Client(
            tenant_id=booking_in.tenant_id,
            name=booking_in.client_name,
            email=booking_in.client_email,
            phone=booking_in.client_phone,
        )
        db.add(client)
        await db.flush()
    else:
        # Update name or phone if changed
        if booking_in.client_name and client.name != booking_in.client_name:
            client.name = booking_in.client_name
        if booking_in.client_phone and client.phone != booking_in.client_phone:
            client.phone = booking_in.client_phone
        await db.flush()

    # 8. Create Appointment record (with DB-level GiST exclusion constraint fallback)
    appointment = Appointment(
        tenant_id=booking_in.tenant_id,
        client_id=client.id,
        service_id=service.id,
        user_id=staff.id,
        start_time=start_time,
        end_time=end_time,
        status=AppointmentStatus.CONFIRMED,
        notes=booking_in.notes,
    )
    db.add(appointment)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        err_msg = str(exc)
        if "no_overlapping_staff_appointments" in err_msg or "exclusion" in err_msg.lower() or "conflict" in err_msg.lower():
            raise ConflictError(
                message="Staff member is already booked during this time window.",
                details={"user_id": booking_in.user_id, "start_time": str(start_time), "end_time": str(end_time)},
            )
        raise

    await db.refresh(appointment)

    # 9. Schedule Celery reminder task 24 hours prior to appointment start
    reminder_eta = appointment.start_time - timedelta(hours=24)
    send_reminder.apply_async(args=[appointment.id], eta=reminder_eta)  # type: ignore

    return appointment


@router.post(
    "",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new appointment (Authenticated)",
    description="Creates a new appointment for the authenticated tenant. Verifies client, service, and staff validity, applies service-layer overlap check, and schedules a Celery reminder task.",
    responses={
        201: {"description": "Appointment created successfully", "model": AppointmentResponse},
        401: {"description": "Authentication required", "model": ErrorResponse},
        404: {"description": "Client, service, or staff user not found in current tenant", "model": ErrorResponse},
        409: {"description": "Double-booking detected (Staff already booked)", "model": ErrorResponse},
        422: {"description": "Validation error or inverted time bounds", "model": ErrorResponse},
    },
)
async def create_appointment(
    appointment_in: AppointmentCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new appointment under the current tenant.
    Enforces service-layer staff overlap check and DB-level EXCLUDE USING gist defense-in-depth.
    Dispatches a scheduled Celery reminder task configured for 24 hours prior to appointment start time.
    """
    tenant_id = current_user.tenant_id

    # 1. Validate that client exists and belongs to this tenant
    client_res = await db.execute(
        select(Client).where(Client.id == appointment_in.client_id, Client.tenant_id == tenant_id)
    )
    client = client_res.scalar_one_or_none()
    if not client:
        raise NotFoundError(
            message=f"Client with id {appointment_in.client_id} not found in this tenant",
        )

    # 2. Validate that service exists and belongs to this tenant
    service_res = await db.execute(
        select(Service).where(Service.id == appointment_in.service_id, Service.tenant_id == tenant_id)
    )
    service = service_res.scalar_one_or_none()
    if not service:
        raise NotFoundError(
            message=f"Service with id {appointment_in.service_id} not found in this tenant",
        )

    # 3. Validate that assigned staff member exists and belongs to this tenant
    staff_res = await db.execute(
        select(User).where(User.id == appointment_in.user_id, User.tenant_id == tenant_id)
    )
    staff = staff_res.scalar_one_or_none()
    if not staff:
        raise NotFoundError(
            message=f"Staff user with id {appointment_in.user_id} not found in this tenant",
        )

    # 4. Service-layer Overlap Check (if appointment is not CANCELLED or RESCHEDULED)
    if appointment_in.status not in (AppointmentStatus.CANCELLED, AppointmentStatus.RESCHEDULED):
        await check_staff_overlap(
            db=db,
            tenant_id=tenant_id,
            user_id=appointment_in.user_id,
            start_time=appointment_in.start_time,
            end_time=appointment_in.end_time,
        )

    # 5. Create and persist appointment record (with DB-level constraint fallback)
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
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        err_msg = str(exc)
        if "no_overlapping_staff_appointments" in err_msg or "exclusion" in err_msg.lower() or "conflict" in err_msg.lower():
            raise ConflictError(
                message="Staff member is already booked during this time window.",
                details={"user_id": appointment_in.user_id, "start_time": str(appointment_in.start_time), "end_time": str(appointment_in.end_time)},
            )
        raise

    await db.refresh(appointment)

    # 6. Schedule Celery reminder task 24 hours prior to appointment start time
    reminder_eta = appointment.start_time - timedelta(hours=24)
    send_reminder.apply_async(args=[appointment.id], eta=reminder_eta)  # type: ignore

    return appointment


@router.get(
    "",
    response_model=List[AppointmentResponse],
    summary="List appointments with optional status filtering",
    description="Retrieves a list of all appointments belonging to the authenticated tenant. Supports filtering by lifecycle status (`?status=confirmed`).",
    responses={
        200: {"description": "List of appointments", "model": List[AppointmentResponse]},
        401: {"description": "Authentication required", "model": ErrorResponse},
    },
)
async def list_appointments(
    status_filter: Optional[AppointmentStatus] = Query(None, alias="status", description="Filter appointments by status"),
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
    summary="Get appointment details with eager-loaded relations",
    description="Retrieves full details of an appointment including joined Client, Service, and Staff User records.",
    responses={
        200: {"description": "Detailed appointment object", "model": AppointmentDetailResponse},
        401: {"description": "Authentication required", "model": ErrorResponse},
        404: {"description": "Appointment not found in current tenant", "model": ErrorResponse},
    },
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
        raise NotFoundError(message="Appointment not found")
    return appointment


@router.put(
    "/{appointment_id}",
    response_model=AppointmentResponse,
    summary="Update or reschedule an appointment",
    description="Updates appointment details, status, or schedule. Re-evaluates staff overlap availability if time or assigned staff changes.",
    responses={
        200: {"description": "Updated appointment object", "model": AppointmentResponse},
        401: {"description": "Authentication required", "model": ErrorResponse},
        404: {"description": "Appointment not found in current tenant", "model": ErrorResponse},
        409: {"description": "Double-booking detected on new schedule time", "model": ErrorResponse},
        422: {"description": "Validation error", "model": ErrorResponse},
    },
)
async def update_appointment(
    appointment_id: int,
    appointment_in: AppointmentUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Update appointment fields (e.g. status, schedule time, notes, service, staff).
    Enforces service-layer staff overlap check and DB-level exclusion constraint if time or staff changed.
    """
    stmt = select(Appointment).where(
        Appointment.id == appointment_id,
        Appointment.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    appointment = result.scalar_one_or_none()
    if not appointment:
        raise NotFoundError(message="Appointment not found")

    update_data = appointment_in.model_dump(exclude_unset=True)

    # Determine prospective fields for overlap checking
    target_user_id = update_data.get("user_id", appointment.user_id)
    target_start_time = update_data.get("start_time", appointment.start_time)
    target_end_time = update_data.get("end_time", appointment.end_time)
    target_status = update_data.get("status", appointment.status)

    if target_status not in (AppointmentStatus.CANCELLED, AppointmentStatus.RESCHEDULED):
        await check_staff_overlap(
            db=db,
            tenant_id=current_user.tenant_id,
            user_id=target_user_id,
            start_time=target_start_time,
            end_time=target_end_time,
            exclude_appointment_id=appointment.id,
        )

    for field, value in update_data.items():
        setattr(appointment, field, value)

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        err_msg = str(exc)
        if "no_overlapping_staff_appointments" in err_msg or "exclusion" in err_msg.lower() or "conflict" in err_msg.lower():
            raise ConflictError(
                message="Staff member is already booked during this time window.",
                details={"user_id": target_user_id, "start_time": str(target_start_time), "end_time": str(target_end_time)},
            )
        raise

    await db.refresh(appointment)
    return appointment


@router.delete(
    "/{appointment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cancel / Delete an appointment",
    description="Deletes an appointment from the tenant's schedule.",
    responses={
        204: {"description": "Appointment deleted successfully"},
        401: {"description": "Authentication required", "model": ErrorResponse},
        404: {"description": "Appointment not found in current tenant", "model": ErrorResponse},
    },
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
        raise NotFoundError(message="Appointment not found")

    await db.delete(appointment)
    await db.commit()
    return None
