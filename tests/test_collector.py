"""Recolector: libro filtrado por cada tramo, guarda ticks + anuncios + velocidad en un
sondeo, compara contra el sondeo anterior, y no inventa ventas con consultas fallidas o
huecos largos."""

from datetime import timedelta
from decimal import Decimal

import affinage.collector as cm
from affinage.collector import MarketCollector
from affinage.config import MarketConfig
from affinage.models import AdBook, OrderSide, P2PAdvert


async def _nosleep(*a, **k):
    return None


class _FakeClient:
    """Un anuncio por libro; su inventario baja 10 USDT en cada sondeo (precio fijo)."""

    def __init__(self, fail_for=()):
        self._fail = set(fail_for)
        self.calls = []
        self.poll = 0

    async def fetch_book(self, trade_type, method, rows=20, trans_amount=None):
        self.calls.append((method, trade_type, trans_amount))
        if method in self._fail:
            raise RuntimeError("boom")
        ad = P2PAdvert(adv_no=f"{method}-{trade_type.value}", trade_type=trade_type,
                       price=Decimal("1000"), available=Decimal(100 - 10 * self.poll),
                       min_amount=Decimal("0"), max_amount=Decimal("1000000"),
                       methods=(method,), merchant="m")
        return AdBook(trade_type, method, (ad,))


class _FakeRepo:
    def __init__(self):
        self.sweeps = []
        self.purged = []

    async def save_sweep(self, observed_at, source, ticks, observations, velocity):
        self.sweeps.append({"at": observed_at, "source": source, "ticks": ticks,
                            "obs": observations, "vel": velocity})

    async def purge_snapshots(self, before):
        self.purged.append(before)
        return 0


def _cfg(methods, tiers):
    return MarketConfig(methods=methods, tiers=tiers, db_password="x",
                        request_gap_s=0, jitter_s=0)


async def test_poll_once_pide_el_libro_filtrado_por_cada_tramo(monkeypatch):
    monkeypatch.setattr(cm.asyncio, "sleep", _nosleep)
    cfg = _cfg({"A": "PayA", "B": "PayB"}, (Decimal("1000"), Decimal("20000")))
    client, repo = _FakeClient(), _FakeRepo()
    res = await MarketCollector(client, repo, cfg).poll_once()
    assert res.ticks == 8                     # 2 métodos × 2 tabs × 2 tramos
    assert len(client.calls) == 8             # 1 consulta por tramo
    assert {c[2] for c in client.calls} == {"1000", "20000"}
    assert res.ads == 4                       # 1 anuncio por libro, deduplicado entre tramos
    assert res.velocity_rows == 0             # primer sondeo: no hay contra qué comparar


async def test_segundo_sondeo_calcula_velocidad(monkeypatch):
    monkeypatch.setattr(cm.asyncio, "sleep", _nosleep)
    cfg = _cfg({"A": "PayA"}, (Decimal("1000"),))
    client, repo = _FakeClient(), _FakeRepo()
    col = MarketCollector(client, repo, cfg)
    await col.poll_once()
    client.poll = 1                           # el inventario baja 100 → 90
    res = await col.poll_once()
    assert res.velocity_rows == 2             # 1 método × 2 tabs × 1 tramo
    assert all(v.consumed_usdt == Decimal("10") for v in repo.sweeps[1]["vel"])


async def test_consulta_fallida_no_inventa_ventas(monkeypatch):
    monkeypatch.setattr(cm.asyncio, "sleep", _nosleep)
    cfg = _cfg({"A": "PayA", "B": "PayB"}, (Decimal("1000"),))
    client, repo = _FakeClient(), _FakeRepo()
    col = MarketCollector(client, repo, cfg)
    await col.poll_once()
    client._fail = {"PayA"}                   # en la 2.ª foto PayA no se pudo leer
    res = await col.poll_once()
    assert {v.method for v in repo.sweeps[1]["vel"]} == {"PayB"}   # PayA no se compara
    assert res.velocity_rows == 2


async def test_hueco_largo_no_se_compara(monkeypatch):
    monkeypatch.setattr(cm.asyncio, "sleep", _nosleep)
    cfg = _cfg({"A": "PayA"}, (Decimal("1000"),))
    client, repo = _FakeClient(), _FakeRepo()
    col = MarketCollector(client, repo, cfg)
    await col.poll_once()
    col._prev_at -= timedelta(seconds=cfg.poll_interval_s * 10)   # simula una caída larga
    res = await col.poll_once()
    assert res.velocity_rows == 0


async def test_rastreador_rapido_no_escribe_ticks(monkeypatch):
    monkeypatch.setattr(cm.asyncio, "sleep", _nosleep)
    cfg = _cfg({"A": "PayA", "B": "PayB"}, (Decimal("1000"),))
    client, repo = _FakeClient(), _FakeRepo()
    col = MarketCollector(client, repo, cfg, source="fast", methods={"A": "PayA"},
                          interval_s=60, write_ticks=False, purge_every=0)
    res = await col.poll_once()
    assert res.ticks == 0 and res.ads == 2    # solo sus bancos, sin ticks
    assert repo.sweeps[0]["source"] == "fast"
    assert {c[0] for c in client.calls} == {"PayA"}


async def test_rastreador_usa_sus_propios_tramos(monkeypatch):
    monkeypatch.setattr(cm.asyncio, "sleep", _nosleep)
    cfg = _cfg({"A": "PayA"}, (Decimal("1000"), Decimal("20000")))
    client, repo = _FakeClient(), _FakeRepo()
    col = MarketCollector(client, repo, cfg, source="fast", tiers=(Decimal("5000"),),
                          write_ticks=False, purge_every=0)
    await col.poll_once()
    client.poll = 1
    res = await col.poll_once()
    assert {c[2] for c in client.calls} == {"5000"}          # no consulta los del barrido
    assert {v.tier_bs for v in repo.sweeps[1]["vel"]} == {Decimal("5000")}
    assert res.velocity_rows == 2


async def test_purga_periodica(monkeypatch):
    monkeypatch.setattr(cm.asyncio, "sleep", _nosleep)
    cfg = _cfg({"A": "PayA"}, (Decimal("1000"),))
    repo = _FakeRepo()
    col = MarketCollector(_FakeClient(), repo, cfg, purge_every=2)
    await col.poll_once()
    assert repo.purged == []
    await col.poll_once()
    assert len(repo.purged) == 1


def test_intervalo_se_mide_de_inicio_a_inicio():
    assert MarketCollector.remaining(300, 75) == 225
    assert MarketCollector.remaining(300, 320) == 0
