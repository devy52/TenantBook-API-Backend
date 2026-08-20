from fastapi import APIRouter

from app.api.auth import router as auth_router
from app.api.services import router as services_router
from app.api.deps import get_current_user, require_role, security

# Router stubs for milestones in progress
tenants_router = APIRouter(prefix="/tenants", tags=["tenants"])
appointments_router = APIRouter(prefix="/appointments", tags=["appointments"])
webhooks_router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Consolidated master API router
api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(tenants_router)
api_router.include_router(services_router)
api_router.include_router(appointments_router)
api_router.include_router(webhooks_router)

__all__ = [
    "api_router",
    "auth_router",
    "services_router",
    "tenants_router",
    "appointments_router",
    "webhooks_router",
    "get_current_user",
    "require_role",
    "security",
]
