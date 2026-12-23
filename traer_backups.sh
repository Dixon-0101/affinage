#!/usr/bin/env bash
# Trae a tu laptop los respaldos comprimidos de ad_snapshots y los VERIFICA con su sha256.
# No borra nada en el servidor (borrar allí lo decides tú, a mano, después de verificar).
#
# Uso:      ./traer_backups.sh
# Requiere: export AFFINAGE_SSH=usuario@servidor
# Opcional: AFFINAGE_BACKUPS_LOCAL=carpeta destino (por defecto ~/affinage_backups)
#           AFFINAGE_BACKUPS_REMOTE=carpeta en el servidor (por defecto ~/affinage/backups)
set -euo pipefail

: "${AFFINAGE_SSH:?define AFFINAGE_SSH, p. ej.: export AFFINAGE_SSH=usuario@server.example}"
local_dir="${AFFINAGE_BACKUPS_LOCAL:-$HOME/affinage_backups}"
remote_dir="${AFFINAGE_BACKUPS_REMOTE:-affinage/backups}"
mkdir -p "$local_dir"

# --ignore-existing: lo ya traído no se vuelve a bajar ni se pisa; --partial retoma si se corta la red.
# Los .partial (respaldos a medio escribir) se excluyen.
rsync -av --ignore-existing --partial --exclude '*.partial' "$AFFINAGE_SSH:$remote_dir/" "$local_dir/"

cd "$local_dir"
shopt -s nullglob
archivos=(ad_snapshots_*.csv.gz.sha256)
if [[ ${#archivos[@]} -eq 0 ]]; then echo "No hay respaldos todavía en $local_dir."; exit 0; fi
echo "--- verificando ${#archivos[@]} respaldo(s) con sha256"
sha256sum -c "${archivos[@]}"
echo "OK. Respaldos en: $local_dir ($(du -sh . | cut -f1))"
