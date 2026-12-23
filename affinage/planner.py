"""Planificador de precios para un maker (dominio puro, sin red ni DB).

Para cada precio que el usuario podría poner en su anuncio dice: en qué POSICIÓN quedaría,
cuántos USDT tiene DELANTE, y cuánto tardaría aprox. en llenarse todo, con el flujo de
takers medido por Affinage. Luego cruza la venta (tramo grande) con la recompra (tramo
chico) para dar el margen NETO de cada combinación.

Modelo de tiempo: los takers toman del mejor precio hacia atrás, así que tu anuncio se llena
cuando se consume lo que tienes delante + tu propia cantidad:
    horas ≈ (USDT delante + tu cantidad) / flujo de takers (USDT/h)
Es una APROXIMACIÓN: no ve anuncios nuevos que se te pongan delante, ni takers que eligen
por reputación y no por precio.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from statistics import median

from affinage.models import AdBook, OrderSide

TICK = Decimal("0.01")          # mínimo que mejoras a un anuncio para ponerte delante
OUTLIER_PCT = Decimal("3")      # anuncios a > 3% de la mediana del libro = trampa/error


@dataclass(frozen=True)
class PriceOption:
    """Un precio posible para tu anuncio en un lado del libro."""

    trade_type: OrderSide        # BUY = tu anuncio VENDE USDT (pestaña Comprar); SELL = COMPRA
    price: Decimal
    position: int                # 1 = primero del libro
    ahead_usdt: Decimal          # inventario de los anuncios que quedan delante de ti
    vs_best_pct: Decimal         # cuánto más "caro para el taker" que el mejor (+ = más margen)
    hours: float | None          # tiempo aprox. para llenar tu cantidad (None = sin flujo)


def _better_or_equal(side: OrderSide, other: Decimal, mine: Decimal) -> bool:
    """¿El precio ``other`` queda delante del tuyo? (empate = delante: llegó primero)."""
    return other <= mine if side is OrderSide.BUY else other >= mine


def drop_outliers(book: AdBook, max_dev_pct: Decimal = OUTLIER_PCT) -> tuple[AdBook, int]:
    """Quita anuncios con precio a más de ``max_dev_pct`` de la mediana del libro (precios
    trampa o errores: el 03-nov hubo uno ~25% fuera en Pago Móvil). Devuelve (libro, quitados)."""
    if len(book.ads) < 3:
        return book, 0
    mid = Decimal(str(median(a.price for a in book.ads)))
    kept = tuple(a for a in book.ads if abs(a.price / mid - 1) * 100 <= max_dev_pct)
    return AdBook(book.trade_type, book.method, kept), len(book.ads) - len(kept)


def price_options(book: AdBook, qty_usdt: Decimal, flow_usdt_h: Decimal | None,
                  max_position: int = 10, tick: Decimal = TICK) -> list[PriceOption]:
    """Precios candidatos: el que te deja justo delante del anuncio N (N = 1..max_position)
    y el de quedarte último del top. Sin repetir precio."""
    ads = book.ads
    if not ads:
        return []
    side = book.trade_type
    selling = side is OrderSide.BUY
    # vender: un tick más barato que el anuncio N; comprar: un tick más caro. Binance trae
    # precios con 3 decimales: se redondea al tick hacia el lado que te deja delante.
    rounding = ROUND_FLOOR if selling else ROUND_CEILING
    step = -tick if selling else tick
    best = ads[0].price
    candidates = [(ads[k].price + step).quantize(tick, rounding)
                  for k in range(min(max_position, len(ads)))]
    candidates.append(ads[-1].price)                   # al final del top: el máximo margen
    by_position: dict[int, PriceOption] = {}
    for price in candidates:
        if price <= 0:
            continue
        ahead = [a for a in ads if _better_or_equal(side, a.price, price)]
        ahead_usdt = sum((a.available for a in ahead), Decimal(0))
        vs_best = ((price / best - 1) if selling else (1 - price / best)) * 100
        hours = (float((ahead_usdt + qty_usdt) / flow_usdt_h)
                 if flow_usdt_h and flow_usdt_h > 0 else None)
        option = PriceOption(side, price, len(ahead) + 1, ahead_usdt, vs_best, hours)
        # mismo puesto con dos precios: quedarse con el de más margen
        kept = by_position.get(option.position)
        if kept is None or option.vs_best_pct > kept.vs_best_pct:
            by_position[option.position] = option
    return [by_position[p] for p in sorted(by_position)]


def efficient(options: list[PriceOption], time_slack: float = 1.1) -> list[PriceOption]:
    """Solo las opciones que valen la pena: se descarta un precio si otro da MÁS margen en
    casi el mismo tiempo (≤ 10% más). Así aparecen los escalones del libro (un precio un poco
    más atrás que salta mucho en margen) en vez de puestos fijos."""
    if any(o.hours is None for o in options):
        return options
    return [o for i, o in enumerate(options)
            if i == 0   # el más rápido siempre se muestra
            or not any(other.vs_best_pct > o.vs_best_pct and other.hours <= o.hours * time_slack
                       for other in options)]


@dataclass(frozen=True)
class CyclePlan:
    """Vender a ``sell.price`` y recomprar a ``buy.price``."""

    sell: PriceOption
    buy: PriceOption
    gross_pct: Decimal           # sell/buy − 1
    net_pct: Decimal             # menos la comisión de Binance en cada pierna
    profit_usdt: Decimal         # sobre el capital
    hours: float | None          # venta + recompra (en serie)


def plan_cycles(sells: list[PriceOption], buys: list[PriceOption], capital_usdt: Decimal,
                fee_pct_per_side: Decimal) -> list[CyclePlan]:
    """Todas las combinaciones venta × recompra con su margen neto y tiempo total."""
    plans = []
    for s in sells:
        for b in buys:
            gross = (s.price / b.price - 1) * 100
            net = gross - 2 * fee_pct_per_side
            hours = s.hours + b.hours if s.hours is not None and b.hours is not None else None
            plans.append(CyclePlan(s, b, gross, net, capital_usdt * net / 100, hours))
    return plans
