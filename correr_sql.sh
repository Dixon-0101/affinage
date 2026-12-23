#!/usr/bin/env bash
# Corre un .sql LOCAL en la base de Affinage del servidor, sin push/pull ni copiar el archivo,
# y guarda la salida en un archivo para poder leerla sin copiar y pegar.
#
# Uso:      ./correr_sql.sh sql/archivo.sql [opciones de psql, p. ej. -v nick=DemoTrader -v days=7]
# Con sed:  sed "s/3 AS days/7 AS days/" sql/archivo.sql | ./correr_sql.sh /dev/stdin
# Requiere: export AFFINAGE_SSH=usuario@servidor   (acceso SSH del usuario, con su llave)
# Opcional: AFFINAGE_OUT=carpeta de salidas (por defecto ~/affinage_salidas, fuera del repo)
set -euo pipefail

: "${AFFINAGE_SSH:?define AFFINAGE_SSH, p. ej.: export AFFINAGE_SSH=root@server.example}"
archivo="${1:?uso: $0 archivo.sql [opciones de psql]}"
shift
salidas="${AFFINAGE_OUT:-$HOME/affinage_salidas}"
mkdir -p "$salidas"
destino="$salidas/$(basename "$archivo" .sql)_$(date +%Y%m%d_%H%M%S).txt"

# Las opciones extra viajan escapadas hasta el psql del contenedor.
extra=$(printf ' %q' "$@")
ssh "$AFFINAGE_SSH" "docker exec -i affinage-db-1 psql -U affinage -d affinage${extra}" \
  < "$archivo" | tee "$destino"
echo "→ salida guardada en $destino" >&2
