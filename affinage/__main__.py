"""Punto de entrada: ``python -m affinage <comando>``.

    init      crea las tablas que falten (idempotente)
    collect   barrido de 5 min: todos los bancos (ticks + anuncios + velocidad)
    track     rastreador de 1 min: solo los bancos del usuario (anuncios + velocidad fina)
    plan      planificador de precios: posición, tiempo y margen neto de cada precio posible
              (p.ej. ``plan --banco Banesco --capital 500 --venta 100000 --recompra 5000``)
    archive   respalda en ``.csv.gz`` los días completos de anuncios crudos anteriores a ``--hasta``
              (sin borrar; con ``--purgar`` también los borra de la base). La purga automática del
              recolector ya respalda sola si hay ``AFFINAGE_ARCHIVE_DIR``.

Config por entorno (``AFFINAGE_*``); ver ``.env.example``.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from affinage.archiver import VET, SnapshotArchiver
from affinage.collector import MarketCollector, _amount_str
from affinage.config import MarketConfig
from affinage.db import build_engine, create_schema
from affinage.models import OrderSide
from affinage.planner import drop_outliers, efficient, plan_cycles, price_options
from affinage.public_market import PublicMarketClient
from affinage.repository import MarketRepository


async def _init(config: MarketConfig) -> None:
    """Crea el esquema. Reintenta: collector y tracker arrancan a la vez y pueden chocar
    creando la misma tabla en el primer despliegue (el segundo intento ya la encuentra)."""
    engine = build_engine(config)
    try:
        for attempt in range(1, 4):
            try:
                await create_schema(engine)
                print("Esquema listo (market_ticks, ad_snapshots, ad_velocity).")
                return
            except Exception as exc:  # noqa: BLE001
                if attempt == 3:
                    raise
                print(f"init falló ({exc!r}); reintento en 2 s...")
                await asyncio.sleep(2)
    finally:
        await engine.dispose()


async def _run(config: MarketConfig, action: str) -> None:
    engine = build_engine(config)
    client = PublicMarketClient(asset=config.asset, fiat=config.fiat)
    archiver = None
    if action == "collect" and config.archive_dir:   # solo el recolector purga
        archiver = SnapshotArchiver(engine, Path(config.archive_dir), config.archive_max_days_per_run)
        print(f"Purga con respaldo comprimido en {config.archive_dir} (retención "
              f"{config.snapshot_retention_days} días).")
    repo = MarketRepository(engine, archiver)
    if action == "collect":
        collector = MarketCollector(client, repo, config, source="sweep")
        methods = config.methods
    else:  # track
        collector = MarketCollector(client, repo, config, source="fast",
                                    methods=config.fast_methods,
                                    interval_s=config.fast_interval_s,
                                    tiers=config.fast_tiers,
                                    write_ticks=False, purge_every=0)
        methods = config.fast_methods
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    tiers = config.tiers if action == "collect" else config.fast_tiers
    print(f"Affinage [{action}]: {', '.join(methods)} × 2 tabs × {len(tiers)} tramos "
          f"cada {collector.interval_s:.0f}s. Ctrl+C para salir.")
    try:
        await collector.run(stop)
    finally:
        await engine.dispose()


async def _archive(config: MarketConfig, args) -> None:
    """Respalda (y con --purgar, borra) los días completos anteriores a ``--hasta``."""
    if not args.hasta:
        raise SystemExit("Falta --hasta AAAA-MM-DD (se respaldan los días completos ANTERIORES a esa fecha)")
    before = datetime.combine(date.fromisoformat(args.hasta), time.min, tzinfo=VET)
    directory = Path(args.dir or config.archive_dir or "backups")
    engine = build_engine(config)
    try:
        done = await SnapshotArchiver(engine, directory).archive_before(before, delete=args.purgar)
    finally:
        await engine.dispose()
    if not done:
        print("Nada que respaldar (no hay días completos con filas antes de esa fecha).")
    for d in done:
        borrado = f", borradas {d.deleted:,}" if args.purgar else ""
        print(f"{d.day}: {d.rows:,} filas → {d.path} ({d.size_bytes / 1e6:.1f} MB){borrado}")
    print(f"Total: {sum(d.rows for d in done):,} filas en {len(done)} día(s) · {directory}")


MAX_REAL_HOURS = 4   # más allá, el mercado se mueve antes de que te llenen: no es un plan


def _fmt_hours(hours: float | None) -> str:
    if hours is None:
        return "sin flujo"
    if hours > MAX_REAL_HOURS:
        return f"> {MAX_REAL_HOURS} h (irreal)"
    return f"≈ {hours * 60:.0f} min" if hours < 1 else f"≈ {hours:.1f} h"


def _print_side(title: str, options) -> None:
    print(f"\n{title}")
    print(f"  {'pos':>3}  {'precio':>12}  {'vs mejor':>9}  {'USDT delante':>13}  tiempo")
    for o in options:
        print(f"  {o.position:>3}  {o.price:>12.2f}  {o.vs_best_pct:>+8.2f}%  "
              f"{o.ahead_usdt:>13,.0f}  {_fmt_hours(o.hours)}")


def _pick(options, limit: int = 6) -> list:
    """Columnas/filas de la matriz: las opciones eficientes (ningún otro precio da más margen
    en casi el mismo tiempo); si sobran, las más rápidas + la de máximo margen."""
    chosen = efficient(options)
    return chosen if len(chosen) <= limit else chosen[:limit - 1] + chosen[-1:]


async def _plan(config: MarketConfig, args) -> None:
    method = config.methods.get(args.banco, args.banco)   # "BDV" o "BancoDeVenezuela"
    capital = Decimal(str(args.capital))
    fee = Decimal(str(args.comision))
    client = PublicMarketClient(asset=config.asset, fiat=config.fiat)
    engine = build_engine(config)
    repo = MarketRepository(engine)
    since = datetime.now(timezone.utc) - timedelta(hours=args.horas)
    sides = []
    try:
        for tab, tier, title in ((OrderSide.BUY, args.venta, "VENDER (tu anuncio en Comprar)"),
                                 (OrderSide.SELL, args.recompra, "RECOMPRAR (tu anuncio en Vender)")):
            tier = Decimal(str(tier))
            book = await client.fetch_book(tab, method, rows=20, trans_amount=_amount_str(tier))
            if args.yo:
                book = type(book)(book.trade_type, book.method,
                                  tuple(a for a in book.ads if a.merchant != args.yo))
            book, dropped = drop_outliers(book)
            # el flujo se mide en el tramo configurado más cercano al pedido
            flow_tier = min(config.tiers, key=lambda t: abs(t - tier))
            flow, source = await repo.taker_flow(method, tab.value, flow_tier, since)
            options = price_options(book, capital, flow, max_position=args.posiciones)
            flow_txt = (f"takers ≈ {flow:,.0f} USDT/h ({source}, tramo {flow_tier:,.0f}, "
                        f"últimas {args.horas:g} h)" if flow is not None else "sin datos de flujo")
            extra = f" · {dropped} anuncio(s) trampa ignorados" if dropped else ""
            _print_side(f"{title} · tramo {tier:,.0f} Bs · {flow_txt}{extra}", options)
            sides.append(options)
    finally:
        await engine.dispose()

    sells, buys = sides
    if not sells or not buys:
        print("\nUno de los dos libros salió vacío: no hay ciclos que calcular.")
        return
    plans = {(p.sell.position, p.buy.position): p
             for p in plan_cycles(sells, buys, capital, fee)}
    cols = _pick(buys)
    print(f"\nCICLOS · neto tras {fee}% de comisión por lado · USDT sobre {capital} · "
          f"tiempo venta + recompra")
    print("  venta \\ recompra " + "".join(f"{'pos ' + str(b.position):>22}" for b in cols))
    for s in _pick(sells):
        cells = []
        for b in cols:
            p = plans[(s.position, b.position)]
            hrs = ("?" if p.hours is None else f">{MAX_REAL_HOURS}h!" if p.hours > MAX_REAL_HOURS
                   else f"{p.hours * 60:.0f}m" if p.hours < 1 else f"{p.hours:.1f}h")
            cells.append(f"{p.net_pct:+.2f}% {p.profit_usdt:+.1f} {hrs}")
        print(f"  pos {s.position:<14}" + "".join(f"{c:>22}" for c in cells))
    print("\nTiempo = (USDT delante + tu capital) ÷ flujo de takers: aproximado. No ve anuncios "
          "nuevos que se te pongan delante ni takers que eligen por reputación.")


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="affinage")
    parser.add_argument("action", choices=["init", "collect", "track", "plan", "archive"])
    parser.add_argument("--banco", default="Banesco", help="Banesco, BDV, BNC… o el payType")
    parser.add_argument("--capital", type=float, default=500, help="USDT del ciclo")
    parser.add_argument("--venta", type=float, default=100000, help="tramo (Bs) donde vendes")
    parser.add_argument("--recompra", type=float, default=5000, help="tramo (Bs) donde recompras")
    parser.add_argument("--comision", type=float, default=0.25, help="%% de Binance por lado")
    parser.add_argument("--horas", type=float, default=2, help="ventana para medir el flujo")
    parser.add_argument("--posiciones", type=int, default=10, help="hasta qué puesto mostrar")
    parser.add_argument("--yo", default=None, help="tu apodo en Binance (no te cuenta delante)")
    parser.add_argument("--hasta", default=None, help="archive: respalda los días completos ANTERIORES a esta fecha (AAAA-MM-DD, hora de Venezuela)")
    parser.add_argument("--purgar", action="store_true", help="archive: además borra de la base lo respaldado y verificado")
    parser.add_argument("--dir", default=None, help="archive: carpeta de destino (por defecto AFFINAGE_ARCHIVE_DIR o ./backups)")
    args = parser.parse_args()
    config = MarketConfig.from_env()
    if args.action == "init":
        asyncio.run(_init(config))
    elif args.action == "plan":
        logging.getLogger().setLevel(logging.WARNING)
        asyncio.run(_plan(config, args))
    elif args.action == "archive":
        asyncio.run(_archive(config, args))
    else:
        asyncio.run(_run(config, args.action))


if __name__ == "__main__":
    main()
