from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_role
from core.database import get_db
from models.service import Service
from models.user import User, UserRole
from schemas.common import ErrorResponse
from schemas.service import ServiceCreate, ServiceResponse, ServiceUpdate

router = APIRouter(prefix="/services", tags=["services"])


@router.get(
    "",
    response_model=List[ServiceResponse],
    summary="List tenant services",
    description="Retrieves all active services offered by the authenticated tenant.",
    responses={
        200: {"description": "List of tenant services", "model": List[ServiceResponse]},
        401: {"description": "Authentication required", "model": ErrorResponse},
    },
)
async def list_services(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieve all active services for the current tenant.
    """
    stmt = (
        select(Service)
        .where(Service.tenant_id == current_user.tenant_id)
        .order_by(Service.name)
    )
    result = await db.execute(stmt)
    services = result.scalars().all()
    return services


@router.post(
    "",
    response_model=ServiceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new service",
    description="Provisions a new bookable service under the current tenant organization. Requires `owner` or `admin` role.",
    responses={
        201: {"description": "Service successfully created", "model": ServiceResponse},
        401: {"description": "Authentication required", "model": ErrorResponse},
        403: {"description": "Insufficient permissions (Staff blocked)", "model": ErrorResponse},
        422: {"description": "Validation error in request payload", "model": ErrorResponse},
    },
)
async def create_service(
    service_in: ServiceCreate,
    current_user: User = Depends(require_role("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new service under the authenticated tenant.
    Requires role: owner or admin.
    """
    service = Service(
        tenant_id=current_user.tenant_id,
        name=service_in.name,
        description=service_in.description,
        price=service_in.price,
        duration=service_in.duration,
        is_active=service_in.is_active,
    )
    db.add(service)
    await db.commit()
    await db.refresh(service)
    return service


@router.get(
    "/{service_id}",
    response_model=ServiceResponse,
    summary="Get service details by ID",
    description="Retrieves a single service offering by its ID. Enforces tenant boundary isolation.",
    responses={
        200: {"description": "Service details", "model": ServiceResponse},
        401: {"description": "Authentication required", "model": ErrorResponse},
        404: {"description": "Service not found under current tenant", "model": ErrorResponse},
    },
)
async def get_service(
    service_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a specific service by ID belonging to the current tenant.
    """
    stmt = select(Service).where(
        Service.id == service_id,
        Service.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    service = result.scalar_one_or_none()
    if not service:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service not found",
        )
    return service


@router.put(
    "/{service_id}",
    response_model=ServiceResponse,
    summary="Update service details",
    description="Updates fields of an existing service (name, price, duration, active status). Requires `owner` or `admin` role.",
    responses={
        200: {"description": "Service updated successfully", "model": ServiceResponse},
        401: {"description": "Authentication required", "model": ErrorResponse},
        403: {"description": "Insufficient permissions (Staff blocked)", "model": ErrorResponse},
        404: {"description": "Service not found under current tenant", "model": ErrorResponse},
        422: {"description": "Validation error in request payload", "model": ErrorResponse},
    },
)
async def update_service(
    service_id: int,
    service_in: ServiceUpdate,
    current_user: User = Depends(require_role("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """
    Update a service belonging to the current tenant.
    Requires role: owner or admin.
    """
    stmt = select(Service).where(
        Service.id == service_id,
        Service.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    service = result.scalar_one_or_none()
    if not service:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service not found",
        )

    update_data = service_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(service, field, value)

    await db.commit()
    await db.refresh(service)
    return service


@router.delete(
    "/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a service (Owner only)",
    description="Deletes a service from the tenant's catalog. Strict role guard: only the `owner` role is authorized.",
    responses={
        204: {"description": "Service deleted successfully"},
        401: {"description": "Authentication required", "model": ErrorResponse},
        403: {"description": "Forbidden (Only owners can delete services)", "model": ErrorResponse},
        404: {"description": "Service not found under current tenant", "model": ErrorResponse},
    },
)
async def delete_service(
    service_id: int,
    current_user: User = Depends(require_role(UserRole.OWNER)),
    db: AsyncSession = Depends(get_db),
):
    """
    Delete a service belonging to the tenant.
    
    ROLE-GUARD: Only users with the 'owner' role can delete services.
    Staff and Admin roles will receive a 403 Forbidden.
    """
    stmt = select(Service).where(
        Service.id == service_id,
        Service.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    service = result.scalar_one_or_none()
    if not service:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service not found",
        )

    await db.delete(service)
    await db.commit()
    return None
