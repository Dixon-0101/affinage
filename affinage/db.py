"""Engine async y creación del esquema (driver psycopg 3)."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from affinage.config import MarketConfig
from affinage.schema import metadata


def build_engine(config: MarketConfig, echo: bool = False) -> AsyncEngine:
    """Engine async contra la base de Affinage. Uno por proceso."""
    return create_async_engine(config.sqlalchemy_url, echo=echo, pool_pre_ping=True)


async def create_schema(engine: AsyncEngine) -> None:
    """Crea las tablas que falten (idempotente)."""
    async with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            # Necesaria para el índice GIN trigram de ad_snapshots.merchant.
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(metadata.create_all)
