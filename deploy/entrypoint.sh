#!/bin/sh
set -e

echo "Starting TenantBook application..."

# Apply database migrations if running as API web service
if [ "$1" = "uvicorn" ] || [ "$RUN_MIGRATIONS" = "true" ]; then
    echo "Applying Alembic database migrations..."
    alembic upgrade head
    echo "Migrations applied successfully."
fi

# Execute the main container command
exec "$@"
