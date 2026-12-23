#!/usr/bin/env bash
# psql contra la base de Affinage a través del túnel (tunel_bd.sh debe estar abierto), como el usuario de SOLO LECTURA.
# La contraseña se lee del llavero (servicio 'affinage_ro'); nunca va en argumentos, archivos ni historial.
# Uso:  ./psql_local.sh -f sql/mercado_bancos.sql
#       ./psql_local.sh -v nick=DemoTrader -v days=7 -f sql/perfil_comerciante.sql
#       ./psql_local.sh -c "SELECT COUNT(*) FROM ad_snapshots;"
# Requiere: Docker (usa la imagen postgres:17 solo como cliente) y un Python con `keyring`.
set -euo pipefail
PY="${AFFINAGE_PY:-python3}"
PUERTO_LOCAL="${AFFINAGE_PUERTO_LOCAL:-15434}"
PGPASSWORD="$("$PY" -c "import keyring,sys; p=keyring.get_password('affinage_ro','affinage_ro'); sys.exit('Falta la contraseña en el llavero: corre scripts/guardar_password_lectura.py') if not p else print(p)")"
export PGPASSWORD
# -e PGPASSWORD (sin valor) toma la variable del entorno: no aparece en la línea de comandos.
# Si se pasa -f archivo.sql (en cualquier posición), el archivo se manda por stdin para no montar carpetas.
args=(); archivo=""
while [[ $# -gt 0 ]]; do
  if [[ "$1" == "-f" ]]; then archivo="${2:?falta el archivo después de -f}"; shift 2
  else args+=("$1"); shift; fi
done
if [[ -n "$archivo" ]]; then
  exec docker run --rm -i --network host -e PGPASSWORD postgres:17 \
    psql -h 127.0.0.1 -p "$PUERTO_LOCAL" -U affinage_ro -d affinage "${args[@]}" < "$archivo"
fi
exec docker run --rm -i --network host -e PGPASSWORD postgres:17 \
  psql -h 127.0.0.1 -p "$PUERTO_LOCAL" -U affinage_ro -d affinage "${args[@]}"
