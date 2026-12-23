"""Modelos de dominio del mercado P2P (datos de SOLO LECTURA, sin red ni DB).

Self-contained: ``P2PAdvert``/``AdBook`` model the public order book;
``MarketTick`` is the compact observation stored over time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from pathlib import Path


class OrderSide(str, Enum):
    """Lado del taker = pestaña del order book público."""
    BUY = "BUY"    # pestaña "Comprar": el anunciante VENDE USDT (ordenados de más barato a más caro)
    SELL = "SELL"  # pestaña "Vender": el anunciante COMPRA USDT (ordenados de más caro a más barato)


@dataclass(frozen=True)
class P2PAdvert:
    """Un anuncio P2P público ya traducido a tipos de dominio.

    ``price`` y ``min_amount``/``max_amount`` en fiat (VES); ``available`` en el activo
    (USDT). El precio se guarda con su precisión original (hasta 3 decimales), nunca se trunca.
    """

    adv_no: str
    trade_type: OrderSide
    price: Decimal
    available: Decimal          # surplusAmount: USDT disponibles en el anuncio
    min_amount: Decimal         # minSingleTransAmount (VES)
    max_amount: Decimal         # maxSingleTransAmount (VES)
    methods: tuple[str, ...]    # identificadores de tradeMethods ("BancoDeVenezuela"…)
    merchant: str               # nickName del anunciante
    finish_rate: Decimal | None = None   # monthFinishRate (0..1), reputación reciente
    month_orders: int | None = None      # monthOrderCount
    is_merchant: bool = False
    badge: str | None = None

    def accepts_amount(self, fiat_amount: Decimal) -> bool:
        """¿Un monto en VES cae dentro de los límites por operación del anuncio?"""
        return self.min_amount <= fiat_amount <= self.max_amount


@dataclass(frozen=True)
class AdBook:
    """Un lado del libro (una pestaña) para un método, con los anuncios en el orden que
    los devuelve Binance (el mejor para el taker primero)."""

    trade_type: OrderSide
    method: str
    ads: tuple[P2PAdvert, ...]

    def __len__(self) -> int:
        return len(self.ads)

    @property
    def best_price(self) -> Decimal | None:
        return self.ads[0].price if self.ads else None

    def price_at(self, position: int) -> Decimal | None:
        """Precio del anuncio en ``position`` (1-indexado) o ``None`` si no existe."""
        if position < 1 or position > len(self.ads):
            return None
        return self.ads[position - 1].price

    def for_amount(self, fiat_amount: Decimal) -> "AdBook":
        """Sublibro con solo los anuncios que aceptan ``fiat_amount`` (mismo orden)."""
        kept = tuple(a for a in self.ads if a.accepts_amount(fiat_amount))
        return AdBook(self.trade_type, self.method, kept)


@dataclass(frozen=True)
class MarketTick:
    """Observación COMPACTA del libro en un instante, para UN (método, tab, tramo de monto).
    Es la unidad que se guarda en el tiempo (la memoria del mercado). No guarda anuncios
    crudos, sino las métricas del tramo."""

    method: str
    trade_type: OrderSide
    tier_bs: Decimal
    best_price: Decimal | None
    vwap: Decimal | None
    depth_usdt: Decimal
    n_ads: int


def _vwap_to_fill(book: AdBook, target_usdt: Decimal) -> Decimal | None:
    """Precio promedio ponderado por cantidad para llenar ``target_usdt`` recorriendo el
    libro desde el mejor para el taker. None si está vacío. Si no hay profundidad para todo,
    pondera con lo que haya (no inventa liquidez)."""
    if target_usdt <= 0 or not book.ads:
        return None
    filled = Decimal(0)
    cost = Decimal(0)
    for ad in book.ads:
        take = min(ad.available, target_usdt - filled)
        if take <= 0:
            break
        cost += take * ad.price
        filled += take
        if filled >= target_usdt:
            break
    return (cost / filled) if filled > 0 else None


def tick_from_book(book: AdBook, tier_bs: Decimal) -> MarketTick:
    """Calcula el ``MarketTick`` de un tramo a partir del libro de ese (método, tab):
    filtra a los anuncios que aceptan ``tier_bs`` y resume. El VWAP se calcula para la
    cantidad de USDT que ~equivale a ``tier_bs`` al mejor precio del tramo."""
    sub = book.for_amount(tier_bs)
    best = sub.best_price
    depth = sum((a.available for a in sub.ads), Decimal(0))
    vwap = _vwap_to_fill(sub, tier_bs / best) if best and best > 0 else None
    return MarketTick(
        method=book.method, trade_type=book.trade_type, tier_bs=tier_bs,
        best_price=best, vwap=vwap, depth_usdt=depth, n_ads=len(sub.ads),
    )


# --- Velocidad: cuánto inventario se consume por anuncio entre dos fotos -------------------

AdKey = tuple[str, OrderSide, str]   # (método, tab, advNo)


@dataclass(frozen=True)
class AdObservation:
    """Un anuncio visto en un sondeo, deduplicado entre las consultas de tramo del mismo
    (método, tab). ``tiers_seen`` dice en QUÉ consultas de tramo apareció en el top: la
    velocidad de un tramo solo compara anuncios vistos en ESA consulta en las dos fotos (si
    no, un anuncio que solo bajó de puesto parecería vendido)."""

    method: str
    trade_type: OrderSide
    adv_no: str
    price: Decimal
    surplus: Decimal            # USDT que le quedan (surplusAmount)
    min_bs: Decimal
    max_bs: Decimal
    merchant: str
    n_methods: int              # >1 = el anuncio acepta varios bancos: su consumo no es atribuible a uno solo
    tiers_seen: frozenset[Decimal]

    @property
    def key(self) -> AdKey:
        return (self.method, self.trade_type, self.adv_no)


def merge_observations(obs: dict[AdKey, AdObservation], book: AdBook, method: str,
                       tier: Decimal) -> None:
    """Agrega los anuncios de una consulta de tramo a ``obs``. Si el anuncio ya apareció en
    otra consulta del mismo sondeo, solo suma el tramo a ``tiers_seen`` (no se duplica)."""
    for ad in book.ads:
        key: AdKey = (method, book.trade_type, ad.adv_no)
        prev = obs.get(key)
        if prev is not None:
            obs[key] = AdObservation(**{**prev.__dict__, "tiers_seen": prev.tiers_seen | {tier}})
            continue
        obs[key] = AdObservation(
            method=method, trade_type=book.trade_type, adv_no=ad.adv_no, price=ad.price,
            surplus=ad.available, min_bs=ad.min_amount, max_bs=ad.max_amount,
            merchant=ad.merchant, n_methods=len(ad.methods), tiers_seen=frozenset({tier}),
        )


@dataclass(frozen=True)
class AdVelocity:
    """Lo que pasó en un (método, tab, tramo) entre dos fotos. ``consumed_usdt`` es el piso
    de lo tomado: inventario que bajó SIN cambio de precio (órdenes abiertas; si luego se
    cancelan vuelven y aparecen como ``restocked_usdt``)."""

    method: str
    trade_type: OrderSide
    tier_bs: Decimal
    interval_s: float
    consumed_usdt: Decimal      # bajó con el mismo precio → tomado por takers
    edited_usdt: Decimal        # bajó pero cambió el precio → ambiguo (edición), NO se cuenta
    restocked_usdt: Decimal     # subió → reposición del maker u orden cancelada
    compared: int               # anuncios vistos en el tramo en las dos fotos
    exited: int                 # estaban y ya no se ven: vendido entero, editado o empujado fuera del top
    exited_usdt: Decimal        # inventario que tenían al salir (destino incierto)
    entered: int                # anuncios nuevos en el top del tramo
    depth_usdt: Decimal         # profundidad actual del tramo (para tiempo de vaciado)


def compute_velocity(prev: dict[AdKey, AdObservation], curr: dict[AdKey, AdObservation],
                     books: set[tuple[str, OrderSide]], tiers, interval_s: float) -> list[AdVelocity]:
    """Compara dos fotos y devuelve la velocidad por (método, tab, tramo). Solo para los
    ``books`` (método, tab) leídos COMPLETOS en ambas fotos: si una consulta falló, sus
    anuncios parecerían haber salido todos."""
    rows: list[AdVelocity] = []
    for method, tab in sorted(books, key=lambda b: (b[0], b[1].value)):
        for tier in tiers:
            p = {k: o for k, o in prev.items()
                 if k[0] == method and k[1] == tab and tier in o.tiers_seen}
            c = {k: o for k, o in curr.items()
                 if k[0] == method and k[1] == tab and tier in o.tiers_seen}
            consumed = edited = restocked = exited_usdt = Decimal(0)
            compared = exited = 0
            for key, before in p.items():
                after = c.get(key)
                if after is None:
                    exited += 1
                    exited_usdt += before.surplus
                    continue
                compared += 1
                delta = after.surplus - before.surplus
                if delta < 0:
                    if after.price == before.price:
                        consumed += -delta
                    else:
                        edited += -delta
                elif delta > 0:
                    restocked += delta
            rows.append(AdVelocity(
                method=method, trade_type=tab, tier_bs=tier, interval_s=interval_s,
                consumed_usdt=consumed, edited_usdt=edited, restocked_usdt=restocked,
                compared=compared, exited=exited, exited_usdt=exited_usdt,
                entered=sum(1 for k in c if k not in p),
                depth_usdt=sum((o.surplus for o in c.values()), Decimal(0)),
            ))
    return rows


@dataclass(frozen=True)
class ArchivedDay:
    """Un día (hora de Venezuela) de ``ad_snapshots`` respaldado en un ``.csv.gz`` verificado."""

    day: date
    rows: int
    path: Path
    size_bytes: int
    sha256: str
    max_id: int          # mayor id exportado: el borrado solo toca filas con id <= max_id
    deleted: int = 0     # filas borradas de la base tras verificar el respaldo
