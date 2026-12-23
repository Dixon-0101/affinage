"""Configuración del recolector y de su base de datos."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal

# Banco (nombre legible) -> payType REAL de Binance (descubierto del adv/search público).
DEFAULT_METHODS: dict[str, str] = {
    "Banesco": "Banesco",
    "BDV": "BancoDeVenezuela",
    "PagoMovil": "PagoMovil",
    "BNC": "BNCBancoNacional",
    "Provincial": "Provincial",
    "Bancamiga": "Bancamiga",
    "Mercantil": "Mercantil",
}

# Bancos del rastreador rápido (1 min): los del usuario + los candidatos a abrir/automatizar.
DEFAULT_FAST_METHODS: dict[str, str] = {
    "Banesco": "Banesco",
    "BDV": "BancoDeVenezuela",
    "BNC": "BNCBancoNacional",
    "Bancamiga": "Bancamiga",
}

# Tramos del rastreador: solo los de la estrategia (recompra 5k, intermedio 20k, venta 100k);
# 4 bancos × 2 tabs × 3 tramos = 24 consultas/min. Los demás tramos los cubre el barrido.
DEFAULT_FAST_TIERS: tuple[Decimal, ...] = tuple(Decimal(x) for x in ("5000", "20000", "100000"))

# Tramos de monto (VES) para resumir cada libro. Personalizables (env AFFINAGE_TIERS).
# 5.000: justo sobre el mínimo de Pago Móvil (4.670 Bs); 5k/10k: punto medio margen vs nº de pagos;
# 100k/200k: la venta con mínimos altos.
DEFAULT_TIERS: tuple[Decimal, ...] = tuple(
    Decimal(x) for x in ("1000", "5000", "10000", "20000", "100000", "200000"))


@dataclass(frozen=True)
class MarketConfig:
    asset: str = "USDT"
    fiat: str = "VES"
    methods: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_METHODS))
    tiers: tuple[Decimal, ...] = DEFAULT_TIERS
    rows: int = 20                     # anuncios por consulta (profundidad del tope del libro)
    poll_interval_s: float = 300.0     # barrido completo cada 5 min, de inicio a inicio
    request_gap_s: float = 1.0         # pausa base entre consultas (~3 min por barrido de 84)
    jitter_s: float = 1.5              # jitter aleatorio sumado a las pausas
    # Rastreador rápido (velocidad fina en los bancos del usuario)
    fast_methods: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_FAST_METHODS))
    fast_interval_s: float = 60.0      # 24 consultas cada minuto (4 bancos × 2 tabs × 3 tramos)
    fast_tiers: tuple[Decimal, ...] = DEFAULT_FAST_TIERS
    # Retención de los anuncios crudos (ad_snapshots); ticks y velocidad se guardan siempre
    snapshot_retention_days: int = 45
    # Respaldo comprimido de lo que se purga (carpeta; None = sin respaldo, borra directo)
    archive_dir: str | None = None
    archive_max_days_per_run: int = 2
    # Base de datos propia
    db_user: str = "affinage"
    db_password: str = ""
    db_name: str = "affinage"
    db_host: str = "127.0.0.1"
    db_port: int = 5434

    @property
    def sqlalchemy_url(self) -> str:
        return (f"postgresql+psycopg://{self.db_user}:{self.db_password}"
                f"@{self.db_host}:{self.db_port}/{self.db_name}")

    @classmethod
    def from_env(cls) -> "MarketConfig":
        """Lee ``AFFINAGE_*`` del entorno. La contraseña es obligatoria para no arrancar
        contra una base sin credencial."""
        password = os.environ.get("AFFINAGE_DB_PASSWORD")
        if not password:
            raise RuntimeError("Falta AFFINAGE_DB_PASSWORD en el entorno")
        tiers_env = os.environ.get("AFFINAGE_TIERS")  # p.ej. "1000,5000,10000,20000,100000,200000"
        tiers = _tiers(tiers_env) if tiers_env else DEFAULT_TIERS
        fast_tiers_env = os.environ.get("AFFINAGE_FAST_TIERS")  # p.ej. "5000,20000,100000"
        fast_tiers = _tiers(fast_tiers_env) if fast_tiers_env else DEFAULT_FAST_TIERS
        fast_env = os.environ.get("AFFINAGE_FAST_METHODS")  # payTypes, p.ej. "Banesco,BancoDeVenezuela"
        fast_methods = ({x.strip(): x.strip() for x in fast_env.split(",") if x.strip()}
                        if fast_env else dict(DEFAULT_FAST_METHODS))
        return cls(
            methods=dict(DEFAULT_METHODS),
            tiers=tiers,
            rows=int(os.environ.get("AFFINAGE_ROWS", "20")),
            poll_interval_s=float(os.environ.get("AFFINAGE_POLL_INTERVAL_S", "300")),
            fast_methods=fast_methods,
            fast_interval_s=float(os.environ.get("AFFINAGE_FAST_INTERVAL_S", "60")),
            fast_tiers=fast_tiers,
            snapshot_retention_days=int(os.environ.get("AFFINAGE_RETENTION_DAYS", "45")),
            archive_dir=os.environ.get("AFFINAGE_ARCHIVE_DIR") or None,
            archive_max_days_per_run=int(os.environ.get("AFFINAGE_ARCHIVE_MAX_DAYS", "2")),
            db_user=os.environ.get("AFFINAGE_DB_USER", "affinage"),
            db_password=password,
            db_name=os.environ.get("AFFINAGE_DB_NAME", "affinage"),
            db_host=os.environ.get("AFFINAGE_DB_HOST", "127.0.0.1"),
            db_port=int(os.environ.get("AFFINAGE_DB_PORT", "5434")),
        )


def _tiers(raw: str) -> tuple[Decimal, ...]:
    """"5000, 20000,100000" → (Decimal("5000"), …)."""
    return tuple(Decimal(x.strip()) for x in raw.split(",") if x.strip())
