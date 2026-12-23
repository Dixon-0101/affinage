"""MarketTick: resumen compacto de un tramo del libro (la unidad que se guarda en el tiempo)."""

from decimal import Decimal

from affinage.models import AdBook, OrderSide, P2PAdvert, tick_from_book


def _ad(price, avail, lo, hi):
    return P2PAdvert(
        adv_no="x", trade_type=OrderSide.BUY, price=Decimal(price), available=Decimal(avail),
        min_amount=Decimal(lo), max_amount=Decimal(hi), methods=("Banesco",), merchant="m")


def test_tick_resume_el_tramo_y_filtra_por_limites():
    book = AdBook(OrderSide.BUY, "Banesco", (
        _ad("990", "100", "0", "100000"),
        _ad("992", "200", "0", "100000"),
        _ad("995", "50", "50000", "100000"),   # mínimo 50.000: NO acepta un tramo de 1.000
    ))
    tick = tick_from_book(book, Decimal("1000"))
    assert tick.method == "Banesco" and tick.trade_type == OrderSide.BUY
    assert tick.tier_bs == Decimal("1000")
    assert tick.best_price == Decimal("990")
    assert tick.n_ads == 2
    assert tick.depth_usdt == Decimal("300")


def test_tick_vwap_pondera_por_cantidad():
    book = AdBook(OrderSide.BUY, "BancoDeVenezuela", (
        _ad("990", "0.5", "0", "100000"),
        _ad("992", "100", "0", "100000"),
    ))
    tick = tick_from_book(book, Decimal("1000"))
    assert tick.best_price == Decimal("990")
    assert Decimal("990") < tick.vwap < Decimal("992")


def test_tick_tramo_sin_anuncios_es_vacio_no_revienta():
    book = AdBook(OrderSide.SELL, "Mercantil", (
        _ad("1000", "100", "80000", "200000"),
    ))
    tick = tick_from_book(book, Decimal("1000"))
    assert tick.n_ads == 0
    assert tick.best_price is None and tick.vwap is None
    assert tick.depth_usdt == Decimal("0")
