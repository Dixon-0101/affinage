"""Esquema de la base de Affinage.

- ``market_ticks``: una fila por (sondeo, método, tab, tramo). Resumen compacto del libro
  (mejor precio, VWAP, profundidad). Se guarda para siempre.
- ``ad_snapshots``: cada anuncio visto en cada sondeo (crudo). Pesado → se purga a los
  ``snapshot_retention_days``. Sirve para recalcular la velocidad si mejora la lógica.
- ``ad_velocity``: lo consumido por (método, tab, tramo) entre dos fotos. Compacto, para
  siempre. ``source`` = ``sweep`` (barrido de 5 min, todos los bancos) o ``fast`` (rastreador
  de 1 min, solo los bancos del usuario).
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Table,
    func,
)

metadata = MetaData()

market_ticks = Table(
    "market_ticks",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    # Instante del SONDEO (igual para todos los ticks de una pasada → snapshot coherente).
    Column("observed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("method", String(40), nullable=False),      # payType ("Banesco", "BancoDeVenezuela"…)
    Column("trade_type", String(4), nullable=False),   # "BUY" (Comprar) | "SELL" (Vender)
    Column("tier_bs", Numeric(20, 2), nullable=False), # monto de referencia del tramo (VES)
    Column("best_price", Numeric(20, 8), nullable=True),
    Column("vwap", Numeric(20, 8), nullable=True),
    Column("depth_usdt", Numeric(24, 8), nullable=False),
    Column("n_ads", Integer, nullable=False),
    Index("ix_market_ticks_series", "method", "trade_type", "tier_bs", "observed_at"),
    Index("ix_market_ticks_observed_at", "observed_at"),
)

ad_snapshots = Table(
    "ad_snapshots",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("observed_at", DateTime(timezone=True), nullable=False),
    Column("source", String(8), nullable=False),        # "sweep" | "fast"
    Column("method", String(40), nullable=False),
    Column("trade_type", String(4), nullable=False),
    Column("adv_no", String(40), nullable=False),
    Column("price", Numeric(20, 8), nullable=False),
    Column("surplus_usdt", Numeric(24, 8), nullable=False),
    Column("min_bs", Numeric(20, 2), nullable=False),
    Column("max_bs", Numeric(20, 2), nullable=False),
    Column("merchant", String(80), nullable=False),
    Column("n_methods", SmallInteger, nullable=False),
    Column("tiers_seen", String(80), nullable=False),  # p.ej. "1000|20000"
    Index("ix_ad_snapshots_ad", "method", "trade_type", "adv_no", "observed_at"),
    Index("ix_ad_snapshots_observed_at", "observed_at"),
    # Acelera búsquedas por apodo (merchant ILIKE '%nick%') sin recorrer toda la tabla.
    Index(
        "ix_ad_snapshots_merchant_trgm",
        "merchant",
        postgresql_using="gin",
        postgresql_ops={"merchant": "gin_trgm_ops"},
    ),
)

ad_velocity = Table(
    "ad_velocity",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("observed_at", DateTime(timezone=True), nullable=False),  # fin del intervalo
    Column("source", String(8), nullable=False),
    Column("method", String(40), nullable=False),
    Column("trade_type", String(4), nullable=False),
    Column("tier_bs", Numeric(20, 2), nullable=False),
    Column("interval_s", Numeric(10, 2), nullable=False),
    Column("consumed_usdt", Numeric(24, 8), nullable=False),
    Column("edited_usdt", Numeric(24, 8), nullable=False),
    Column("restocked_usdt", Numeric(24, 8), nullable=False),
    Column("compared", Integer, nullable=False),
    Column("exited", Integer, nullable=False),
    Column("exited_usdt", Numeric(24, 8), nullable=False),
    Column("entered", Integer, nullable=False),
    Column("depth_usdt", Numeric(24, 8), nullable=False),
    Index("ix_ad_velocity_series", "source", "method", "trade_type", "tier_bs", "observed_at"),
)
