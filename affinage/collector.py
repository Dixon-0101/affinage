"""Recolector del mercado P2P: barrido de 5 min (todos los bancos) y rastreador rápido de
1 min (bancos del usuario). Es el mismo componente con distintos parámetros.

Cada sondeo recorre banco × (Comprar, Vender) × tramo, pidiendo el libro YA FILTRADO por el
monto (``transAmount``, como la web). Por qué no 1 consulta por (banco, tab) derivando los
tramos: los 20 mejores anuncios sin filtrar suelen ser mayoristas y los tramos chicos salían
VACÍOS (02-nov: hasta 91 de 98 sondeos vacíos en el tramo de 1.000 Bs).

De cada sondeo se guarda, en una transacción:
- ``market_ticks``: resumen por tramo (solo el barrido, para una serie de 5 min uniforme);
- ``ad_snapshots``: cada anuncio visto (deduplicado entre tramos);
- ``ad_velocity``: lo consumido desde el sondeo ANTERIOR del mismo recolector.

La velocidad solo se calcula para los libros (banco, tab) leídos completos en las dos fotos,
y no se calcula si hubo un hueco largo (caída): comparar contra una foto vieja inventaría
"ventas". Escalona las consultas con jitter y mide el intervalo de inicio a inicio.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from decimal import Decimal
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from affinage.config import MarketConfig
from affinage.models import (
    AdKey,
    AdObservation,
    MarketTick,
    OrderSide,
    compute_velocity,
    merge_observations,
    tick_from_book,
)
from affinage.public_market import PublicMarketClient
from affinage.repository import MarketRepository

logger = logging.getLogger(__name__)

# Si entre dos sondeos pasó más de N intervalos (caída, reinicio), no se compara.
MAX_GAP_INTERVALS = 3


@dataclass(frozen=True)
class SweepResult:
    ticks: int
    ads: int
    velocity_rows: int


class MarketCollector:
    def __init__(self, client: PublicMarketClient, repo: MarketRepository,
                 config: MarketConfig, *, source: str = "sweep",
                 methods: dict[str, str] | None = None, interval_s: float | None = None,
                 tiers: tuple[Decimal, ...] | None = None,
                 write_ticks: bool = True, purge_every: int = 12) -> None:
        """``purge_every``: cada cuántos sondeos purgar anuncios crudos viejos (0 = nunca;
        basta con que UN recolector purgue, el barrido lo hace ~cada hora)."""
        self._client = client
        self._repo = repo
        self._config = config
        self._source = source
        self._methods = methods if methods is not None else config.methods
        self._interval = interval_s if interval_s is not None else config.poll_interval_s
        self._tiers = tiers if tiers is not None else config.tiers
        self._write_ticks = write_ticks
        self._purge_every = purge_every
        self._prev: dict[AdKey, AdObservation] | None = None
        self._prev_at: datetime | None = None
        self._prev_books: set[tuple[str, OrderSide]] = set()
        self._polls = 0

    @property
    def interval_s(self) -> float:
        return self._interval

    async def poll_once(self) -> SweepResult:
        observed_at = datetime.now(timezone.utc)
        ticks: list[MarketTick] = []
        obs: dict[AdKey, AdObservation] = {}
        complete: set[tuple[str, OrderSide]] = set()
        for name, pay_type in self._methods.items():
            for tab in (OrderSide.BUY, OrderSide.SELL):
                book_ok = True
                for tier in self._tiers:
                    try:
                        book = await self._client.fetch_book(
                            tab, pay_type, rows=self._config.rows,
                            trans_amount=_amount_str(tier))
                    except Exception as exc:  # noqa: BLE001 - una consulta que falle no tumba el sondeo
                        logger.warning("[%s] falló %s %s %s: %s",
                                       self._source, name, tab.value, tier, exc)
                        book_ok = False
                        continue
                    if self._write_ticks:
                        ticks.append(tick_from_book(book, tier))
                    merge_observations(obs, book, pay_type, tier)
                    await self._gap()
                if book_ok:
                    complete.add((pay_type, tab))

        velocity = []
        if self._prev is not None:
            interval = (observed_at - self._prev_at).total_seconds()
            if interval <= MAX_GAP_INTERVALS * self._interval:
                velocity = compute_velocity(self._prev, obs, complete & self._prev_books,
                                            self._tiers, interval)
            else:
                logger.warning("[%s] hueco de %.0f s desde el sondeo anterior: no se calcula "
                               "velocidad en este sondeo", self._source, interval)

        await self._repo.save_sweep(observed_at, self._source, ticks, list(obs.values()), velocity)
        self._prev, self._prev_at, self._prev_books = obs, observed_at, complete
        self._polls += 1
        if self._purge_every and self._polls % self._purge_every == 0:
            cutoff = observed_at - timedelta(days=self._config.snapshot_retention_days)
            try:
                purged = await self._repo.purge_snapshots(cutoff)
            except Exception as exc:  # noqa: BLE001 - un respaldo fallido no debe tumbar el sondeo
                logger.exception("[%s] respaldo/purga falló; no se borró lo no respaldado: %s",
                                 self._source, exc)
                purged = 0
            if purged:
                logger.info("[%s] purgados %s anuncios crudos anteriores a %s",
                            self._source, purged, cutoff.date())

        result = SweepResult(ticks=len(ticks), ads=len(obs), velocity_rows=len(velocity))
        logger.info("[%s] sondeo: %s ticks, %s anuncios, %s filas de velocidad (%s)",
                    self._source, result.ticks, result.ads, result.velocity_rows,
                    observed_at.isoformat())
        return result

    async def run(self, stop: asyncio.Event) -> None:
        """Bucle hasta ``stop``: sondea y duerme lo que falte para completar el intervalo."""
        while not stop.is_set():
            started = time.monotonic()
            try:
                await self.poll_once()
            except Exception as exc:  # noqa: BLE001 - el bucle nunca debe morir por un sondeo
                logger.exception("[%s] el sondeo falló entero: %s", self._source, exc)
            delay = (self.remaining(self._interval, time.monotonic() - started)
                     + random.uniform(0, self._config.jitter_s))
            await self._sleep_or_stop(stop, delay)

    @staticmethod
    def remaining(interval_s: float, elapsed_s: float) -> float:
        """Cuánto dormir para que entre inicios de sondeo pasen ``interval_s`` (nunca negativo)."""
        return max(0.0, interval_s - elapsed_s)

    async def _gap(self) -> None:
        await asyncio.sleep(self._config.request_gap_s + random.uniform(0, self._config.jitter_s))

    @staticmethod
    async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
        """Duerme ``seconds`` pero se despierta de una si piden parar."""
        try:
            await asyncio.wait_for(stop.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass


def _amount_str(tier) -> str:
    """Monto del tramo como lo manda la web ("20000", sin decimales si es entero)."""
    return str(int(tier)) if tier == int(tier) else str(tier)
