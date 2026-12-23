#!/usr/bin/env bash
# Abre un túnel SSH: tu puerto local 15434 -> la base de Affinage en el servidor (127.0.0.1:5434).
# Déjalo corriendo en una terminal mientras se consulta; se cierra con Ctrl+C.
# Requiere: export AFFINAGE_SSH=usuario@servidor  (con tu llave SSH; mejor que no sea root)
# Escucha SOLO en 127.0.0.1 de tu laptop (nadie más en tu red puede usarlo).
set -euo pipefail
: "${AFFINAGE_SSH:?define AFFINAGE_SSH, p. ej.: export AFFINAGE_SSH=usuario@server.example}"
PUERTO_LOCAL="${AFFINAGE_PUERTO_LOCAL:-15434}"
echo "Túnel: 127.0.0.1:${PUERTO_LOCAL} -> ${AFFINAGE_SSH}:5434 (Ctrl+C para cerrar). Se reconecta solo si se cae." >&2
# Bucle de reconexión: si la red o la sesión SSH se cae, reintenta cada 5 s (Ctrl+C lo detiene).
trap 'echo "Túnel cerrado." >&2; exit 0' INT TERM
while true; do
  ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -L "127.0.0.1:${PUERTO_LOCAL}:127.0.0.1:5434" "$AFFINAGE_SSH" || true
  echo "$(date '+%H:%M:%S') túnel caído; reintentando en 5 s..." >&2
  sleep 5
done
