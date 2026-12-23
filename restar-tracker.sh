#!/bin/bash
# Rebuild and restart one 1-minute tracker: ./restar-tracker.sh [tracker|tracker2]
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

export DOCKER_BUILDKIT=1
SERVICE_NAME="${1:-tracker}"

echo "🛑 Stopping $SERVICE_NAME..."
docker compose stop "$SERVICE_NAME" || true
docker compose rm -f "$SERVICE_NAME" || true

echo "🔨 Rebuilding and starting $SERVICE_NAME..."
docker compose up --build -d "$SERVICE_NAME"
echo "✅ $SERVICE_NAME started"
