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
    summary="Idempotent incoming webhook processing",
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
            result = await db.execute(stmt)
            appointment = result.scalar_one_or_none()

            if appointment:
                if event_type in ("appointment.payment_succeeded", "payment_intent.succeeded", "payment.paid"):
                    appointment.status = AppointmentStatus.CONFIRMED
                    await db.commit()
                    logger.info(f"Appointment {appointment.id} confirmed via webhook {payload.event_id}")
                elif event_type in ("appointment.cancelled", "payment.refunded"):
                    appointment.status = AppointmentStatus.CANCELLED
                    await db.commit()
                    logger.info(f"Appointment {appointment.id} cancelled via webhook {payload.event_id}")
                elif event_type in ("appointment.completed",):
                    appointment.status = AppointmentStatus.COMPLETED
                    await db.commit()
                    logger.info(f"Appointment {appointment.id} completed via webhook {payload.event_id}")

        # Mark idempotency state as successfully processed
        redis_client.set(idempotency_key, "completed", xx=True, ex=86400)

        return WebhookResponse(
            status="processed",
            event_id=payload.event_id,
            message=f"Webhook event '{payload.event_type}' processed successfully.",
        )
    except Exception as exc:
        # On fatal failure, release idempotency lock so external gateway can retry
        redis_client.delete(idempotency_key)
        logger.exception(f"Error processing webhook event {payload.event_id}: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process webhook event",
        )
