#!/bin/bash

# Exit immediately if a command exits with a non-zero status.
set -e

# Run database migrations
echo "Running database migrations..."
alembic upgrade head
echo "Migrations complete."

# Start the application
echo "Starting Uvicorn server..."
# Trust forwarded headers only from private addresses (Caddy's IP on the Docker network is dynamic).
exec uvicorn src.main:app --host 0.0.0.0 --port 8000 \
  --proxy-headers \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16}" \
  --timeout-graceful-shutdown 30
