"""Repositorio del mercado: guarda cada sondeo (ticks + anuncios + velocidad) y lo lee."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncEngine

from affinage.archiver import SnapshotArchiver
from affinage.models import AdObservation, AdVelocity, MarketTick
from affinage.schema import ad_snapshots, ad_velocity, market_ticks


class MarketRepository:
    def __init__(self, engine: AsyncEngine, archiver: SnapshotArchiver | None = None) -> None:
        """``archiver``: si se pasa, la purga de anuncios crudos respalda antes de borrar."""
        self._engine = engine
        self._archiver = archiver

    async def save_sweep(self, observed_at: datetime, source: str, ticks: list[MarketTick],
                         observations: list[AdObservation], velocity: list[AdVelocity]) -> None:
        """Guarda TODO un sondeo en una sola transacción, con el mismo ``observed_at``
        (snapshot coherente: o entra entero o no entra)."""
        async with self._engine.begin() as conn:
            if ticks:
                await conn.execute(insert(market_ticks), [
                    {"observed_at": observed_at, "method": t.method,
                     "trade_type": t.trade_type.value, "tier_bs": t.tier_bs,
                     "best_price": t.best_price, "vwap": t.vwap,
                     "depth_usdt": t.depth_usdt, "n_ads": t.n_ads}
                    for t in ticks])
            if observations:
                await conn.execute(insert(ad_snapshots), [
                    {"observed_at": observed_at, "source": source, "method": o.method,
                     "trade_type": o.trade_type.value, "adv_no": o.adv_no, "price": o.price,
                     "surplus_usdt": o.surplus, "min_bs": o.min_bs, "max_bs": o.max_bs,
                     "merchant": o.merchant[:80], "n_methods": o.n_methods,
                     "tiers_seen": "|".join(str(int(t)) for t in sorted(o.tiers_seen))}
                    for o in observations])
            if velocity:
                await conn.execute(insert(ad_velocity), [
                    {"observed_at": observed_at, "source": source, "method": v.method,
                     "trade_type": v.trade_type.value, "tier_bs": v.tier_bs,
                     "interval_s": Decimal(str(round(v.interval_s, 2))),
                     "consumed_usdt": v.consumed_usdt, "edited_usdt": v.edited_usdt,
                     "restocked_usdt": v.restocked_usdt, "compared": v.compared,
                     "exited": v.exited, "exited_usdt": v.exited_usdt,
                     "entered": v.entered, "depth_usdt": v.depth_usdt}
                    for v in velocity])

    async def purge_snapshots(self, before: datetime) -> int:
        """Borra los anuncios crudos más viejos que ``before`` (la velocidad ya calculada y
        los ticks se conservan). Con archivador, antes los respalda por día (``.csv.gz``
        verificado) y solo borra lo respaldado. Devuelve cuántas filas borró."""
        if self._archiver is not None:
            return await self._archiver.purge_before(before)
        async with self._engine.begin() as conn:
            result = await conn.execute(delete(ad_snapshots).where(ad_snapshots.c.observed_at < before))
            return result.rowcount or 0

    async def taker_flow(self, method: str, trade_type: str, tier_bs: Decimal,
                         since: datetime) -> tuple[Decimal | None, str | None]:
        """USDT/h tomados por takers en (método, tab, tramo) desde ``since``. Prefiere el
        rastreador de 1 min (más fino) y si ese banco no lo tiene, usa el barrido.
        Devuelve (flujo, fuente) o (None, None) si no hay datos."""
        for source in ("fast", "sweep"):
            stmt = (select(func.sum(ad_velocity.c.consumed_usdt), func.sum(ad_velocity.c.interval_s))
                    .where(ad_velocity.c.source == source, ad_velocity.c.method == method,
                           ad_velocity.c.trade_type == trade_type,
                           ad_velocity.c.tier_bs == tier_bs, ad_velocity.c.observed_at >= since))
            async with self._engine.connect() as conn:
                consumed, seconds = (await conn.execute(stmt)).one()
            if seconds:
                return Decimal(consumed or 0) / Decimal(seconds) * 3600, source
        return None, None

    async def latest(self, limit: int = 100) -> list[dict]:
        """Últimos ticks (para una API de lectura / depuración)."""
        stmt = select(market_ticks).order_by(market_ticks.c.observed_at.desc()).limit(limit)
        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            return [dict(r) for r in result.mappings()]
