import logging
from celery import Celery
from core.config import settings

logger = logging.getLogger(__name__)

# Initialize Celery application instance
celery_app = Celery(
    "tenant_book",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["tasks.reminders"],
)

# Configure Celery with JSON serialization and UTC timezone
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=300,  # 5 minutes hard limit
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_acks_late=True,                 # Only ACK task after execution completes
    task_reject_on_worker_lost=True,      # Reject and requeue task if worker is killed mid-task
)

if settings.REDIS_URL.startswith("rediss://"):
    import ssl
    celery_app.conf.update(
        broker_use_ssl={"ssl_cert_reqs": ssl.CERT_NONE},
        redis_backend_use_ssl={"ssl_cert_reqs": ssl.CERT_NONE},
    )

if __name__ == "__main__":
    celery_app.start()
