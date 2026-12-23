"""Guarda en el llavero del sistema la contraseña del usuario de SOLO LECTURA de Affinage (affinage_ro).

Se pide con getpass: no se muestra, no queda en el historial ni en archivos.
Uso (con un Python que tenga `keyring`, p. ej. el venv de automatizacion_p2p):
    python3 scripts/guardar_password_lectura.py
"""

from __future__ import annotations

import getpass

import keyring

SERVICIO = "affinage_ro"
USUARIO = "affinage_ro"


def main() -> None:
    clave = getpass.getpass("Contraseña de affinage_ro (no se muestra): ")
    if not clave:
        raise SystemExit("Vacía: no se guardó nada.")
    keyring.set_password(SERVICIO, USUARIO, clave)
    print("Guardada en el llavero (servicio 'affinage_ro').")


if __name__ == "__main__":
    main()
