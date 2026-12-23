#!/bin/bash
# Rebuild and restart only the 5-minute collector (database untouched).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

export DOCKER_BUILDKIT=1
SERVICE_NAME="collector"

echo "🛑 Stopping $SERVICE_NAME..."
docker compose stop "$SERVICE_NAME" || true
docker compose rm -f "$SERVICE_NAME" || true

echo "🔨 Rebuilding and starting $SERVICE_NAME..."
docker compose up --build -d "$SERVICE_NAME"
echo "✅ $SERVICE_NAME started"
