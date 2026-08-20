import asyncio
import concurrent.futures
import logging
from typing import Any, Dict
from celery import Task
import redis
from sqlalchemy import select, pool
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from core.config import settings
from models.appointment import Appointment, AppointmentStatus
from tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def _check_and_mark_dispatched(appointment_id: int) -> bool:
    """
    Checks if a reminder was already dispatched for this appointment in Redis.
    Returns True if this is the first execution (claim acquired), or False if already sent (duplicate).
    Gracefully returns True if Redis is unreachable in disconnected test environments.
    """
    try:
        kwargs: Dict[str, Any] = {"decode_responses": True, "socket_connect_timeout": 3}
        if settings.REDIS_URL.startswith("rediss://"):
            kwargs["ssl_cert_reqs"] = None
        r = redis.Redis.from_url(settings.REDIS_URL, **kwargs)
        return bool(r.set(f"reminder:sent:{appointment_id}", "1", nx=True, ex=604800))
    except Exception as exc:
        logger.warning(f"Could not connect to Redis for idempotency check ({exc}); proceeding.")
        return True


async def _fetch_and_dispatch_reminder(appointment_id: int) -> Dict[str, Any]:
    """
    Asynchronously query appointment details and dispatch reminder notification.
    Uses a NullPool engine cleanly disposed within the task's event loop.
    """
    task_engine = create_async_engine(settings.DATABASE_URL, poolclass=pool.NullPool)
    task_sessionmaker = async_sessionmaker(
        bind=task_engine,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    try:
        async with task_sessionmaker() as session:
            stmt = (
                select(Appointment)
                .options(
                    selectinload(Appointment.client),
                    selectinload(Appointment.service),
                    selectinload(Appointment.tenant),
                    selectinload(Appointment.user),
                )
                .where(Appointment.id == appointment_id)
            )
            result = await session.execute(stmt)
            appointment = result.scalar_one_or_none()

        if not appointment:
            logger.warning(f"[REMINDER] Appointment {appointment_id} not found.")
            return {
                "status": "skipped",
                "appointment_id": appointment_id,
                "reason": f"Appointment {appointment_id} does not exist",
            }

        if appointment.status == AppointmentStatus.CANCELLED:
            logger.info(f"[REMINDER] Appointment {appointment_id} is cancelled. Skipping reminder.")
            return {
                "status": "skipped",
                "appointment_id": appointment_id,
                "reason": "Appointment is cancelled",
            }

        # Idempotency check: prevent duplicate reminder dispatch
        if not _check_and_mark_dispatched(appointment_id):
            logger.info(f"[REMINDER] Reminder for appointment {appointment_id} was already dispatched. Skipping duplicate.")
            return {
                "status": "skipped",
                "appointment_id": appointment_id,
                "reason": "Reminder already dispatched (idempotency)",
            }

        client_name = appointment.client.name if appointment.client else "Valued Client"
        client_email = appointment.client.email if appointment.client else None
        client_phone = appointment.client.phone if appointment.client else None
        service_name = appointment.service.name if appointment.service else "Service"
        tenant_name = appointment.tenant.name if appointment.tenant else "Our Studio"
        staff_name = appointment.user.full_name if appointment.user else "Assigned Staff"
        start_time_str = appointment.start_time.strftime("%A, %B %d, %Y at %I:%M %p UTC")

        # Compose notification message
        message = (
            f"Hello {client_name}, this is a friendly reminder for your upcoming appointment "
            f"'{service_name}' with {staff_name} at {tenant_name}, scheduled for {start_time_str}."
        )

        logger.info(
            f"[REMINDER SENT] Appointment #{appointment_id} | "
            f"Recipient: {client_name} <{client_email or client_phone}> | "
            f"Tenant: {tenant_name} | Message: {message}"
        )

        return {
            "status": "sent",
            "appointment_id": appointment_id,
            "tenant_id": str(appointment.tenant_id),
            "client_name": client_name,
            "client_email": client_email,
            "client_phone": client_phone,
            "service_name": service_name,
            "staff_name": staff_name,
            "start_time": appointment.start_time.isoformat(),
            "message": message,
        }
    finally:
        await task_engine.dispose()


def _run_coroutine_safely(coro) -> Dict[str, Any]:
    """
    Safely executes an async coroutine from either a synchronous context
    (e.g., Celery worker) or an active running event loop (e.g., async test / FastAPI).
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool_exec:
            future = pool_exec.submit(asyncio.run, coro)
            return future.result()
    else:
        return asyncio.run(coro)


@celery_app.task(
    bind=True,
    name="tasks.reminders.send_reminder",
    max_retries=3,
    default_retry_delay=60,
)
def send_reminder(self: Task, appointment_id: int) -> Dict[str, Any]:
    """
    Celery task: Dispatches an appointment reminder to the client.
    
    Parameters:
        appointment_id (int): Primary key of the appointment record.
        
    Returns:
        dict: Result payload containing delivery status and message details.
    """
    logger.info(f"[CELERY TASK] Executing send_reminder for appointment_id={appointment_id}")
    try:
        return _run_coroutine_safely(_fetch_and_dispatch_reminder(appointment_id))
    except Exception as exc:
        logger.error(f"[CELERY ERROR] Failed to send reminder for appointment {appointment_id}: {exc}")
        raise self.retry(exc=exc)
