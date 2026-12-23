#!/bin/bash
# Rebuild and start the full stack (PostgreSQL + collector + trackers).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

export DOCKER_BUILDKIT=1

echo "🛑 Stopping containers..."
docker compose down || true

echo "🔨 Building and starting all services..."
docker compose up --build -d
echo "✅ Containers started"

echo "👉 Logs: docker compose logs -f collector tracker tracker2"
