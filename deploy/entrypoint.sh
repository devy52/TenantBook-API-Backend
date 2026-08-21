#!/bin/sh
set -e

echo "Starting TenantBook application..."

# Apply database migrations if running as API web service
if [ "$1" = "uvicorn" ] || [ "$RUN_MIGRATIONS" = "true" ]; then
    echo "Applying Alembic database migrations..."
    alembic upgrade head
    echo "Migrations applied successfully."
fi

# Run background Celery worker alongside Uvicorn (enables background tasks on Render Free tier)
if [ "$START_WORKER" != "false" ] && [ "$1" = "uvicorn" ]; then
    echo "Starting Celery worker in background..."
    celery -A tasks.celery_app worker --loglevel=info --concurrency=2 &
fi

# Execute the main container command
exec "$@"

