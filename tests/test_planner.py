"""Planificador: qué posición te da cada precio, cuánto tienes delante, cuánto tardas y el
margen neto del ciclo vender-grande / recomprar-chico."""

from decimal import Decimal as D

from affinage.models import AdBook, OrderSide, P2PAdvert
from affinage.planner import drop_outliers, efficient, plan_cycles, price_options

BUY, SELL = OrderSide.BUY, OrderSide.SELL


def _ad(n, price, avail, side):
    return P2PAdvert(adv_no=str(n), trade_type=side, price=D(price), available=D(avail),
                     min_amount=D("0"), max_amount=D("1000000"), methods=("Banesco",),
                     merchant=f"m{n}")


def _book(side, *rows):
    return AdBook(side, "Banesco", tuple(_ad(i, p, a, side) for i, (p, a) in enumerate(rows)))


def test_vender_ponerse_delante_del_anuncio_n():
    # pestaña Comprar: los vendedores van de más barato a más caro
    book = _book(BUY, ("100.00", 50), ("100.20", 30), ("100.50", 20))
    opts = price_options(book, D("100"), D("200"))
    first, second = opts[0], opts[1]
    assert first.price == D("99.99") and first.position == 1 and first.ahead_usdt == 0
    assert first.hours == 0.5                       # (0 + 100) / 200 USDT/h
    assert second.price == D("100.19") and second.position == 2
    assert second.ahead_usdt == D("50")             # el anuncio de 100.00 queda delante
    assert second.vs_best_pct > 0                   # pides más que el mejor = más margen


def test_recomprar_es_el_espejo_mas_caro_va_primero():
    # pestaña Vender: los compradores van de más caro a más barato
    book = _book(SELL, ("99.00", 40), ("98.80", 60))
    opts = price_options(book, D("100"), D("100"))
    assert opts[0].price == D("99.01") and opts[0].position == 1
    assert opts[1].price == D("98.81") and opts[1].ahead_usdt == D("40")
    assert opts[1].hours == 1.4                     # (40 + 100) / 100


def test_empate_de_precio_queda_delante_y_ultimo_puesto_da_el_maximo_margen():
    book = _book(BUY, ("100.00", 10), ("100.30", 10))
    last = price_options(book, D("10"), D("10"))[-1]
    assert last.price == D("100.30") and last.position == 3   # empatas con el último: detrás
    assert last.ahead_usdt == D("20")


def test_sin_flujo_no_inventa_tiempo():
    book = _book(BUY, ("100.00", 10))
    assert price_options(book, D("10"), None)[0].hours is None


def test_precio_trampa_se_ignora():
    book = _book(SELL, ("125.00", 5), ("100.00", 10), ("99.90", 10), ("99.80", 10))
    clean, dropped = drop_outliers(book)
    assert dropped == 1 and clean.best_price == D("100.00")


def test_ciclo_neto_resta_la_comision_de_las_dos_piernas():
    sell = price_options(_book(BUY, ("101.00", 10)), D("500"), D("1000"))[0]    # 100.99
    buy = price_options(_book(SELL, ("100.00", 10)), D("500"), D("1000"))[0]    # 100.01
    (plan,) = plan_cycles([sell], [buy], D("500"), D("0.25"))
    assert round(plan.gross_pct, 3) == D("0.980")
    assert round(plan.net_pct, 3) == D("0.480")
    assert round(plan.profit_usdt, 1) == D("2.4")
    assert plan.hours == sell.hours + buy.hours


def test_precios_de_3_decimales_se_redondean_al_tick_sin_puestos_repetidos():
    book = _book(BUY, ("100.005", 10), ("100.009", 10), ("100.50", 10))
    opts = price_options(book, D("10"), D("10"))
    assert opts[0].price == D("99.99") and opts[0].position == 1
    assert len({o.position for o in opts}) == len(opts)


def test_eficientes_muestran_el_escalon_y_descartan_lo_dominado():
    # caso real Banesco 03-nov: puestos 1003.xx con poco margen y luego un salto a 1000.01
    book = _book(SELL, ("1003.62", 10), ("1003.12", 10), ("1003.02", 1), ("1000.02", 50))
    opts = price_options(book, D("100"), D("100"))
    kept = efficient(opts)
    jump = next(o for o in opts if o.price == D("1000.03"))      # justo detrás del 1003.02
    assert jump in kept and kept[0] == opts[0]                   # el más rápido siempre queda
    dominated = next(o for o in opts if o.price == D("1003.03"))   # casi mismo tiempo, menos margen
    assert dominated not in kept
