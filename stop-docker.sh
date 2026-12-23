#!/bin/bash
# Stop the stack. Data stays in the affinage_pgdata volume.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

echo "🛑 Stopping containers..."
docker compose down || true
echo "✅ Stack stopped"
