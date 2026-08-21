#!/bin/sh
set -e

# Always ensure working directory is /app
cd /app

echo "Starting TenantBook application in $(pwd)..."

# Apply database migrations if running as API web service
if [ "$1" = "uvicorn" ] || [ "$RUN_MIGRATIONS" = "true" ] || [ -z "$1" ]; then
    echo "Applying Alembic database migrations with /app/alembic.ini..."
    if [ -f "/app/alembic.ini" ]; then
        alembic -c /app/alembic.ini upgrade head || {
            echo "Warning: Alembic migration encountered an error or was skipped. Continuing startup..."
        }
    elif [ -f "alembic.ini" ]; then
        alembic upgrade head || {
            echo "Warning: Alembic migration encountered an error or was skipped. Continuing startup..."
        }
    else
        echo "Warning: alembic.ini not found in /app. Skipping automatic migrations."
    fi
    echo "Migrations step completed."
fi

# Run background Celery worker alongside Uvicorn (enables background tasks on Render Free tier)
if [ "$START_WORKER" != "false" ] && [ "$1" = "uvicorn" ]; then
    echo "Starting Celery worker in background..."
    celery -A tasks.celery_app worker --loglevel=info --concurrency=2 &
fi

# Determine port from Render $PORT env var (defaults to 8000)
APP_PORT="${PORT:-8000}"
APP_WORKERS="${WEB_CONCURRENCY:-2}"

# If first arg is uvicorn, execute with dynamic port and workers
if [ "$1" = "uvicorn" ]; then
    echo "Starting Uvicorn web server on 0.0.0.0:$APP_PORT with $APP_WORKERS worker(s)..."
    exec uvicorn main:app --host 0.0.0.0 --port "$APP_PORT" --workers "$APP_WORKERS"
fi

# Execute any other command passed to container
exec "$@"


