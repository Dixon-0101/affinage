"""Velocidad: qué cuenta como consumido entre dos fotos y qué NO (ediciones, salidas del top,
consultas fallidas)."""

from decimal import Decimal as D

from affinage.models import (
    AdBook,
    AdObservation,
    OrderSide,
    P2PAdvert,
    compute_velocity,
    merge_observations,
)

BUY = OrderSide.BUY
T1, T20 = D("1000"), D("20000")


def _obs(adv, surplus, price="1000", tiers=(T1,), method="Banesco", tab=BUY):
    return AdObservation(method=method, trade_type=tab, adv_no=adv, price=D(price),
                         surplus=D(surplus), min_bs=D("0"), max_bs=D("100000"), merchant="m",
                         n_methods=1, tiers_seen=frozenset(tiers))


def _snap(*observations):
    return {o.key: o for o in observations}


def _one(rows, tier=T1):
    (row,) = [r for r in rows if r.tier_bs == tier]
    return row


def test_baja_con_mismo_precio_es_consumo():
    prev = _snap(_obs("a", "231"), _obs("b", "100"))
    curr = _snap(_obs("a", "30"), _obs("b", "100"))
    v = _one(compute_velocity(prev, curr, {("Banesco", BUY)}, (T1,), 60))
    assert v.consumed_usdt == D("201")      # el caso real del experimento: 231 → 30
    assert v.compared == 2 and v.exited == 0 and v.entered == 0
    assert v.depth_usdt == D("130")


def test_baja_con_cambio_de_precio_es_edicion_no_venta():
    prev = _snap(_obs("a", "334", price="1000"))
    curr = _snap(_obs("a", "312", price="1001"))
    v = _one(compute_velocity(prev, curr, {("Banesco", BUY)}, (T1,), 60))
    assert v.consumed_usdt == 0
    assert v.edited_usdt == D("22")


def test_subida_es_reposicion_u_orden_cancelada():
    prev = _snap(_obs("a", "1205"))
    curr = _snap(_obs("a", "1543"))
    v = _one(compute_velocity(prev, curr, {("Banesco", BUY)}, (T1,), 60))
    assert v.restocked_usdt == D("338") and v.consumed_usdt == 0


def test_anuncio_que_desaparece_es_salida_incierta_no_venta():
    prev = _snap(_obs("a", "50"), _obs("b", "80"))
    curr = _snap(_obs("b", "80"), _obs("c", "40"))
    v = _one(compute_velocity(prev, curr, {("Banesco", BUY)}, (T1,), 60))
    assert v.consumed_usdt == 0
    assert v.exited == 1 and v.exited_usdt == D("50")
    assert v.entered == 1


def test_se_compara_solo_lo_visto_en_la_consulta_de_ese_tramo():
    # "a" se vio en el tramo 20.000 en la 1.ª foto y solo en el 1.000 en la 2.ª: para el
    # tramo 20.000 es una SALIDA del top (bajó de puesto), no una venta.
    prev = _snap(_obs("a", "100", tiers=(T1, T20)))
    curr = _snap(_obs("a", "60", tiers=(T1,)))
    rows = compute_velocity(prev, curr, {("Banesco", BUY)}, (T1, T20), 60)
    assert _one(rows, T1).consumed_usdt == D("40")
    assert _one(rows, T20).consumed_usdt == 0 and _one(rows, T20).exited == 1


def test_libro_incompleto_no_se_compara():
    # Si la consulta de ese libro falló en alguna de las fotos, no entra en ``books``.
    prev = _snap(_obs("a", "100"))
    curr = _snap()
    assert compute_velocity(prev, curr, set(), (T1,), 60) == []


def test_merge_deduplica_el_mismo_anuncio_entre_tramos():
    ad = P2PAdvert(adv_no="x", trade_type=BUY, price=D("996"), available=D("100"),
                   min_amount=D("300"), max_amount=D("50000"),
                   methods=("Banesco", "PagoMovil"), merchant="m")
    obs = {}
    merge_observations(obs, AdBook(BUY, "Banesco", (ad,)), "Banesco", T1)
    merge_observations(obs, AdBook(BUY, "Banesco", (ad,)), "Banesco", T20)
    (o,) = obs.values()
    assert o.tiers_seen == frozenset({T1, T20})
    assert o.n_methods == 2                 # acepta 2 bancos: su consumo no es de uno solo
