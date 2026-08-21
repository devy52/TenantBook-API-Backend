import logging
import uuid
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, status
import redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import get_db
from models.appointment import Appointment, AppointmentStatus
from schemas.common import ErrorResponse
from schemas.webhook import WebhookPayload, WebhookResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def get_redis_client() -> redis.Redis:
    """Returns a Redis client instance with SSL support for webhook idempotency tracking."""
    kwargs: Dict[str, Any] = {
        "decode_responses": True,
        "socket_connect_timeout": 3,
    }
    if settings.REDIS_URL.startswith("rediss://"):
        kwargs["ssl_cert_reqs"] = None
    return redis.from_url(settings.REDIS_URL, **kwargs)


@router.post(
    "",
    response_model=WebhookResponse,
    status_code=status.HTTP_200_OK,
    summary="Process external webhook events idempotently",
    description="Processes asynchronous callbacks (e.g. payment gateway confirmation, external cancellation). Enforces strict idempotency via atomic Redis key reservation (`webhook:idempotency:{tenant_id}:{event_id}`). Duplicate deliveries return HTTP 200 with status `duplicate` and execute zero redundant state mutations.",
    responses={
        200: {"description": "Webhook processed or duplicate recognized", "model": WebhookResponse},
        422: {"description": "Validation error on webhook payload", "model": ErrorResponse},
        500: {"description": "Internal server error during webhook processing", "model": ErrorResponse},
    },
)
async def process_webhook(
    payload: WebhookPayload,
    db: AsyncSession = Depends(get_db),
    redis_client: redis.Redis = Depends(get_redis_client),
):
    """
    Process external webhook events (e.g. payment gateway, external calendar sync).
    Guarantees idempotency via atomic Redis key reservation:
    - Same webhook payload sent twice results in exactly ONE state change.
    - Subsequent identical payloads return status="duplicate" with HTTP 200.
    """
    idempotency_key = f"webhook:idempotency:{payload.tenant_id}:{payload.event_id}"

    # Atomic SETNX (set if not exists) with 24h expiration
    is_new = redis_client.set(idempotency_key, "processing", nx=True, ex=86400)
    if not is_new:
        logger.info(f"Duplicate webhook received for event_id: {payload.event_id}")
        return WebhookResponse(
            status="duplicate",
            event_id=payload.event_id,
            message="Webhook event already processed; single state change preserved.",
        )

    try:
        event_type = payload.event_type.lower()
        appointment_id = payload.data.get("appointment_id")

        if appointment_id:
            stmt = select(Appointment).where(
                Appointment.id == int(appointment_id),
                Appointment.tenant_id == payload.tenant_id,
            )
            res = await db.execute(stmt)
            appointment = res.scalar_one_or_none()

            if appointment:
                if event_type in ("payment.succeeded", "appointment.payment_succeeded"):
                    appointment.status = AppointmentStatus.CONFIRMED
                elif event_type in ("appointment.cancelled", "payment.failed"):
                    appointment.status = AppointmentStatus.CANCELLED
                elif event_type in ("appointment.completed",):
                    appointment.status = AppointmentStatus.COMPLETED

                await db.commit()
                logger.info(
                    f"Webhook {payload.event_id} transitioned appointment {appointment_id} to {appointment.status}"
                )

        # Mark lock state as completed
        redis_client.set(idempotency_key, "completed", ex=86400)

        return WebhookResponse(
            status="processed",
            event_id=payload.event_id,
            message=f"Webhook event '{payload.event_type}' processed successfully.",
        )

    except Exception as exc:
        logger.error(f"Error processing webhook {payload.event_id}: {exc}")
        redis_client.delete(idempotency_key)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process webhook event: {str(exc)}",
        )
